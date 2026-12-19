#!/usr/bin/env python
"""巨潮「实际控制人持股变动」体检：量化它能给现有实控人数据补多少。

结论用途：决定要不要把巨潮接进建图。只读，不改任何数据。
- 接口：https://webapi.cninfo.com.cn/api/sysapi/p_sysapi1033（免费）
- 鉴权：请求头 Accept-Enckey = AES-128-CBC(当前秒级时间戳)，密钥与 IV 都是
  1234567887654321；用 openssl 生成，避免引入加密依赖。
- 统计：缺口覆盖、其中「无实际控制人」占比、两源一致率、真正能新增的边，
  以及新增边里有多少会抢占更强的关系层。
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import polars as pl
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.equity_graph import (  # noqa: E402
    _controller_layer,
    _industry_map,
    _live_symbol_map,
    classify_holder,
)

API = "https://webapi.cninfo.com.cn/api/sysapi/p_sysapi1033"
KEY_HEX = "31323334353637383837363534333231"  # 1234567887654321


def _enckey() -> str:
    ts = str(int(time.time())).encode()
    out = subprocess.run(
        ["openssl", "enc", "-aes-128-cbc", "-K", KEY_HEX, "-iv", KEY_HEX, "-base64", "-A"],
        input=ts,
        capture_output=True,
        check=True,
    )
    return out.stdout.decode().strip()


def _fetch() -> pl.DataFrame:
    headers = {
        "Accept": "*/*",
        "Accept-Enckey": _enckey(),
        "Origin": "https://webapi.cninfo.com.cn",
        "Referer": "https://webapi.cninfo.com.cn/",
        "User-Agent": "Mozilla/5.0",
        "X-Requested-With": "XMLHttpRequest",
    }
    resp = requests.get(API, headers=headers, params={"ctype": ""}, timeout=60)
    resp.raise_for_status()
    records = resp.json().get("records") or []
    rows = [
        {
            "code": r.get("SECCODE"),
            "name": r.get("SECNAME"),
            "controller": (r.get("F006V") or "").replace("\r", " ").strip(),
            "direct": (r.get("F004V") or "").replace("\r", " ").strip(),
            "control_type": r.get("F003V"),
            "ratio": r.get("F002N"),
            "as_of": r.get("ENDDATE"),
        }
        for r in records
    ]
    return pl.DataFrame(rows).sort("as_of").group_by("code").last()


def _parts(name: str) -> frozenset[str]:
    s = (name or "").replace("（", "(").replace("）", ")")
    return frozenset(x for x in re.split(r"[;,，、\s]+", s) if x)


def _holder_counts(data_dir: Path) -> dict[str, int]:
    path = data_dir / "financials" / "holders" / "part.parquet"
    if not path.exists():
        return {}
    df = pl.read_parquet(path, columns=["symbol"])
    return dict(df.group_by("symbol").len().iter_rows())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/app/data")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    data_dir = Path(args.data_dir)

    cn = _fetch()
    ctrl = pl.read_parquet(data_dir / "equity" / "controllers" / "part.parquet")
    ctrl = ctrl.unique(subset=["symbol"])
    stale = _live_symbol_map(data_dir, _holder_counts(data_dir))
    if stale:
        ctrl = ctrl.filter(~pl.col("symbol").is_in(list(stale)))
    ctrl = ctrl.with_columns(pl.col("symbol").str.slice(0, 6).alias("code"))
    joined = ctrl.join(cn.select(["code", "controller", "ratio", "as_of", "control_type"]), on="code", how="left")

    missing = joined.filter(
        pl.col("controller_name").is_null() | (pl.col("controller_name") == "")
    )
    miss_rec = missing.filter(pl.col("controller").is_not_null() & (pl.col("controller") != ""))
    real_fill = miss_rec.filter(pl.col("controller") != "无")
    none_fill = miss_rec.filter(pl.col("controller") == "无")

    both = joined.filter(
        pl.col("controller_name").is_not_null()
        & (pl.col("controller_name") != "")
        & pl.col("controller").is_not_null()
        & (pl.col("controller") != "")
        & (pl.col("controller") != "无")
    )
    same = both.filter(
        pl.struct(["controller_name", "controller"])
        .map_elements(lambda r: _parts(r["controller_name"]) == _parts(r["controller"]), return_dtype=pl.Boolean)
    )
    recent_diff = both.filter(
        pl.struct(["controller_name", "controller"])
        .map_elements(lambda r: _parts(r["controller_name"]) != _parts(r["controller"]), return_dtype=pl.Boolean)
    ).filter(pl.col("as_of") >= "2025-01-01")

    # 模拟「只填空缺」后的新增边：建图顺序 controller 最前，新边可能抢占更强层
    industry = _industry_map(data_dir)
    base = {(a, b) for a, b, *_ in _controller_layer(ctrl, industry)}
    fill = real_fill.select(["code", "controller", "ratio"])
    merged = (
        ctrl.join(fill, on="code", how="left")
        .with_columns(
            pl.coalesce([pl.col("controller_name"), pl.col("controller")]).alias("controller_name"),
            pl.coalesce([pl.col("controller_ratio"), pl.col("ratio")]).alias("controller_ratio"),
        )
        .with_columns(
            pl.when(pl.col("controller_type").is_null())
            .then(
                pl.col("controller_name").map_elements(
                    lambda x: classify_holder(x) if x else None, return_dtype=pl.String
                )
            )
            .otherwise(pl.col("controller_type"))
            .alias("controller_type")
        )
    )
    new_pairs = {(a, b) for a, b, *_ in _controller_layer(merged, industry)} - base

    stronger = []
    graph = data_dir / "equity" / "graph.sqlite"
    if graph.exists():
        con = sqlite3.connect(f"file:{graph}?mode=ro", uri=True)
        try:
            for a, b in new_pairs:
                row = con.execute(
                    "SELECT layer, weight FROM stock_peer WHERE (symbol_a=? AND symbol_b=?)"
                    " OR (symbol_a=? AND symbol_b=?)",
                    (a, b, b, a),
                ).fetchone()
                if row and row[1] > 0.5:
                    stronger.append({"pair": [a, b], "layer": row[0], "weight": row[1]})
        finally:
            con.close()

    report = {
        "ok": True,
        "source": "cninfo p_sysapi1033",
        "records": cn.height,
        "codes": cn["code"].n_unique(),
        "latest_as_of": cn["as_of"].max(),
        "controllers_rows": ctrl.height,
        "with_controller": ctrl.height - missing.height,
        "missing": missing.height,
        "missing_with_record": miss_rec.height,
        "missing_no_controller": none_fill.height,
        "missing_real_name": real_fill.height,
        "overlap": both.height,
        "same_name_set": same.height,
        "same_rate": round(same.height / both.height, 3) if both.height else None,
        "recent_mismatch": recent_diff.height,
        "new_pairs": len(new_pairs),
        "new_pairs_stronger_layer": stronger,
        "verdict": "not_worth_integrating" if len(new_pairs) - len(stronger) <= 20 else "review",
    }
    text = json.dumps(report, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
