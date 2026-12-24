"""P3-D F04 审计意见精确率复核。

抽样口径：
- 全部 ``rule_hits`` 命中 F04 的 ``triggered`` 样本（默认全查）；
- F04 的 ``high`` 样本按固定种子抽 N 只。

复核方式：
- 结构化字段来自东方财富 F10 ``RPT_PCF10_ORIG_REPORT`` 的 ``OPINION_TYPE``；
- 独立证据取同一 ``art_code`` 的年报 PDF，重新跑
  ``delist_audit.classify_audit_opinion``；
- 对 ``triggered`` 样本额外解析上一年年报，确认“连续两年非标”。

产物：
- ``data/delist/f04_precision.json``
- ``data/delist/f04_precision_sample.csv``
"""

from __future__ import annotations

import argparse
import json
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from app.services import delist_audit as da
from app.services import delist_backfill as bf

PRECISION_VERSION = "v1"
DEFAULT_SEED = 20261224
BAD = {"qualified", "disclaimer", "adverse"}


def _sample(df: pl.DataFrame, high_n: int, seed: int) -> pl.DataFrame:
    triggered = df.filter(pl.col("risk_level") == "triggered").sort("symbol")
    high = df.filter(pl.col("risk_level") == "high").sort("symbol")
    if high_n >= high.height:
        picked = high
    else:
        rng = random.Random(seed)
        symbols = high["symbol"].to_list()
        rng.shuffle(symbols)
        picked = high.filter(pl.col("symbol").is_in(symbols[:high_n]))
    return pl.concat([triggered, picked]).unique("symbol", maintain_order=True)


def _parse_one(symbol: str, year: int, art_code: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "year": year,
        "art_code": art_code,
        "type": None,
        "label": None,
        "phrase": None,
        "source": None,
        "error": None,
    }
    if not art_code:
        out["error"] = "no_art_code"
        return out
    try:
        text, source = bf.fetch_announcement_text_with_source(art_code)
        out["source"] = source
        if not text:
            out["error"] = "empty_pdf_text"
            return out
        info = da.classify_audit_opinion(text)
        out.update(
            type=info["opinion_type"],
            label=info["opinion_label"],
            phrase=(info.get("opinion_phrase") or "")[:300],
        )
        if info["opinion_type"] == "unknown":
            out["error"] = "opinion_not_matched"
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:300]
    return out


def _audit_row(row: dict[str, Any], audit_map: dict[tuple[str, int], dict[str, Any]]) -> dict[str, Any]:
    symbol = row["symbol"]
    period = str(row.get("audit_period") or "")
    year = int(period[:4]) if period else 2025
    structured = row.get("audit_opinion")
    cur = audit_map.get((symbol, year), {})
    prev = audit_map.get((symbol, year - 1), {})
    pdf_cur = _parse_one(symbol, year, cur.get("art_code"))
    pdf_prev = None
    # 只有结构化字段声称“上一年也非标”时，才需要复核上一年；
    # 否则 F04 本来就不是触发原因，不能拿上一年意见否定本年 F04。
    if row["risk_level"] == "triggered" and bool(row.get("audit_bad_prev")):
        pdf_prev = _parse_one(symbol, year - 1, prev.get("art_code"))

    pdf_bad = pdf_cur["type"] in BAD
    prev_bad = (pdf_prev or {}).get("type") in BAD if pdf_prev else None
    if pdf_cur["type"] in (None, "unknown"):
        verdict = "uncertain"
    elif pdf_bad:
        verdict = "match"
    else:
        verdict = "mismatch"

    reason = ""
    if verdict == "mismatch":
        if pdf_cur["type"] == "emphasis":
            reason = "pdf_emphasis"
        elif pdf_cur["type"] == "standard":
            reason = "pdf_standard"
        elif pdf_cur["type"] in (None, "unknown"):
            reason = "pdf_unparsed"
        else:
            reason = f"pdf_{pdf_cur['type']}"
    if row["risk_level"] == "triggered" and pdf_bad and prev_bad is False:
        reason = (reason + ";prev_not_bad").strip(";")
        verdict = "mismatch"

    return {
        "symbol": symbol,
        "name": row.get("name"),
        "board": row.get("board"),
        "risk_level": row.get("risk_level"),
        "rule_hits": "|".join(row.get("rule_hits") or []),
        "audit_period": period or None,
        "structured_type": structured,
        "structured_label": row.get("audit_label"),
        "structured_bad_prev": bool(row.get("audit_bad_prev")),
        "pdf_type": pdf_cur["type"],
        "pdf_label": pdf_cur["label"],
        "pdf_phrase": pdf_cur["phrase"],
        "pdf_source": pdf_cur["source"],
        "pdf_error": pdf_cur["error"],
        "prev_pdf_type": (pdf_prev or {}).get("type"),
        "prev_pdf_phrase": (pdf_prev or {}).get("phrase"),
        "prev_pdf_error": (pdf_prev or {}).get("error"),
        "verdict": verdict,
        "reason": reason,
    }


def evaluate(
    data_dir: Path | str,
    *,
    high_sample: int = 30,
    seed: int = DEFAULT_SEED,
    workers: int = 3,
    write: bool = True,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    snap = pl.read_parquet(data_dir / "delist" / "snapshot.parquet")
    pool = snap.filter(pl.col("rule_hits").list.contains("F04"))
    if pool.is_empty():
        return {"ok": False, "reason": "没有 F04 命中样本"}
    sample = _sample(pool, high_sample, seed)

    audit = pl.read_parquet(data_dir / "delist" / "audit_market.parquet")
    audit = audit.filter(pl.col("fiscal_year").is_in([2024, 2025]))
    audit_map = {
        (str(r["symbol"]), int(r["fiscal_year"])): r for r in audit.iter_rows(named=True)
    }

    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = {
            ex.submit(_audit_row, row, audit_map): row["symbol"]
            for row in sample.iter_rows(named=True)
        }
        for fut in as_completed(futures):
            try:
                rows.append(fut.result())
            except Exception as exc:  # noqa: BLE001
                rows.append({"symbol": futures[fut], "verdict": "error", "reason": str(exc)[:300]})
    rows.sort(key=lambda r: (r.get("risk_level") != "triggered", r.get("symbol") or ""))

    total = len(rows)
    match = sum(r["verdict"] == "match" for r in rows)
    mismatch = sum(r["verdict"] == "mismatch" for r in rows)
    uncertain = sum(r["verdict"] in ("uncertain", "error") for r in rows)
    valid = match + mismatch
    reasons: dict[str, int] = {}
    for r in rows:
        if r["verdict"] == "mismatch":
            reasons[r.get("reason") or "unknown"] = reasons.get(r.get("reason") or "unknown", 0) + 1

    out = {
        "ok": True,
        "version": PRECISION_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": str(snap["as_of"].max()) if "as_of" in snap.columns else None,
        "pool": pool.height,
        "pool_triggered": pool.filter(pl.col("risk_level") == "triggered").height,
        "pool_high": pool.filter(pl.col("risk_level") == "high").height,
        "sample": total,
        "seed": seed,
        "match": match,
        "mismatch": mismatch,
        "uncertain": uncertain,
        "precision": round(match * 100 / valid, 1) if valid else None,
        "mismatch_reasons": reasons,
        "note": "match=2025 年报 PDF 复核为非标，且 triggered 样本上一年也为非标；mismatch=PDF 标准/强调/上一年非标不成立；uncertain=PDF 未取到或未匹配。",
        "items": rows,
    }
    if write:
        (data_dir / "delist" / "f04_precision.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        pl.DataFrame(rows).write_csv(data_dir / "delist" / "f04_precision_sample.csv")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="退市 F04 审计意见精确率复核")
    parser.add_argument("--data-dir", default="/app/data")
    parser.add_argument("--high-sample", type=int, default=30, help="high 样本抽样数，-1 表示全查")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()
    n = 10**6 if args.high_sample < 0 else args.high_sample
    out = evaluate(
        args.data_dir,
        high_sample=n,
        seed=args.seed,
        workers=args.workers,
        write=not args.no_write,
    )
    if not out.get("ok"):
        print(out)
        return
    print(
        f"F04 精确率 | 池 {out['pool']}（triggered {out['pool_triggered']} / high {out['pool_high']}）| "
        f"样本 {out['sample']} | 一致 {out['match']} | 不一致 {out['mismatch']} | "
        f"不确定 {out['uncertain']} | 精确率 {out['precision']}% | 原因 {out['mismatch_reasons']}"
    )


if __name__ == "__main__":
    main()
