#!/usr/bin/env python3
"""抓取 A 股标的主营构成（东财 F10），为产业链证据提供可审计依据。

只做“取证 + 机器建议”，不改写主数据：输出
  configs/industry_chains/embodied.main_business.json  原始占比（可提交、可审计）
  configs/industry_chains/embodied.evidence.patch.json 建议等级（需人工确认后合并）

用法：
    python3 scripts/fetch_main_business.py                        # 具身智能全量（仅 A 股）
    python3 scripts/fetch_main_business.py --chain ai_compute     # 其它链
    python3 scripts/fetch_main_business.py --only 688017.SH 002050.SZ
    python3 scripts/fetch_main_business.py --sleep 0.6 --limit 10

关键词来源：``configs/industry_chains/<chain>.keywords.json``（缺失则回退本文件内置的具身关键词）。
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAIN_DIR = ROOT / "backend" / "app" / "configs" / "industry_chains"
OUT_DIR = ROOT / "configs" / "industry_chains"
URL = "https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/PageAjax?code={code}"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"

# 环节关键词：只用于“机器建议”，最终等级必须人工确认
KEYWORDS = {
    "up/reducer": ["减速器", "谐波", "rv", "齿轮箱"],
    "up/ball_screw": ["丝杠", "轴承", "滚柱", "导轨", "传动"],
    "up/motor": ["电机", "伺服", "驱动", "微特"],
    "up/sensor": ["传感", "编码器", "视觉", "力矩", "测距", "触觉"],
    "up/dexterous_hand": ["灵巧手", "末端", "夹爪", "手指"],
    "up/joint_module": ["关节", "结构件", "压铸", "精密结构", "壳体"],
    "up/chip": ["芯片", "soc", "mcu", "集成电路", "处理器", "半导体"],
    "mid/humanoid": ["人形机器人", "机器人", "整机"],
    "mid/mobile": ["机器人", "四足", "协作"],
    "mid/control": ["控制", "算法", "大模型", "软件", "人工智能", "智能"],
    "down/industrial": ["自动化", "智能装备", "成套", "机器人", "系统集成"],
    "down/logistics": ["物流", "仓储", "分拣", "输送", "搬运"],
    "down/service": ["服务机器人", "清洁", "扫地", "家用", "消费"],
    "down/special": ["巡检", "特种", "电力", "安防", "核电"],
}


def to_em_code(symbol: str) -> str:
    code, suffix = symbol.split(".")
    return f"{suffix}{code}"


def fetch(code: str, retries: int = 2, timeout: int = 15) -> dict:
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                URL.format(code=code), headers={"User-Agent": UA, "Accept-Encoding": "gzip"}
            )
            raw = urllib.request.urlopen(req, timeout=timeout).read()
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass
            return json.loads(raw.decode("utf-8"))
        except Exception as exc:  # 网络抖动/限流统一重试
            last = exc
            time.sleep(1.0 + attempt)
    raise RuntimeError(f"{code} 抓取失败: {last}")


def latest_products(payload: dict) -> tuple[str | None, list[dict]]:
    rows = payload.get("zygcfx") or []
    if not rows:
        return None, []
    dates = sorted({r.get("REPORT_DATE") for r in rows if r.get("REPORT_DATE")}, reverse=True)
    if not dates:
        return None, []
    latest = dates[0]
    rows = [r for r in rows if r.get("REPORT_DATE") == latest]
    for op_type in (2, 1):  # 优先按产品，其次按行业
        picked = [r for r in rows if str(r.get("MAINOP_TYPE")) == str(op_type)]
        if picked:
            break
    else:
        picked = rows
    items = [
        {
            "item": (r.get("ITEM_NAME") or "").strip(),
            "ratio": round(float(r.get("MBI_RATIO") or 0), 4),
            "income": r.get("MAIN_BUSINESS_INCOME"),
            "gross_margin": r.get("GROSS_RPROFIT_RATIO"),
        }
        for r in picked
    ]
    items.sort(key=lambda x: x["ratio"], reverse=True)
    return str(latest)[:10], items[:6]


def suggest(node_id: str, items: list[dict], keywords: dict[str, list[str]] | None = None) -> tuple[str, list[str], float]:
    kws = (keywords or KEYWORDS).get(node_id, [])
    hits, matched_ratio = [], 0.0
    for it in items:
        low = it["item"].lower()
        if any(k in low for k in kws):
            hits.append(f"{it['item']} {it['ratio']:.1%}")
            matched_ratio += it["ratio"]
    if not items:
        return "pending", [], 0.0
    if hits and matched_ratio >= 0.3:
        return "solid", hits, round(matched_ratio, 4)
    if hits and matched_ratio >= 0.1:
        return "solid", hits, round(matched_ratio, 4)
    if hits:
        return "concept", hits, round(matched_ratio, 4)
    return "concept", [], 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description="抓取 A 股主营构成")
    parser.add_argument("--only", nargs="*", default=None, help="只抓指定代码")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--sleep", type=float, default=0.4)
    parser.add_argument("--chain", default="embodied", help="链 id，对应 <chain>.json 与 <chain>.keywords.json")
    args = parser.parse_args()

    chain_file = CHAIN_DIR / f"{args.chain}.json"
    keywords_file = OUT_DIR / f"{args.chain}.keywords.json"
    out_file = OUT_DIR / f"{args.chain}.main_business.json"
    patch_file = OUT_DIR / f"{args.chain}.evidence.patch.json"
    keywords = KEYWORDS
    if keywords_file.exists():
        keywords = json.loads(keywords_file.read_text(encoding="utf-8"))
    print(f"链 {args.chain}：主数据 {chain_file.name}，关键词 {len(keywords)} 个环节")

    chain = json.loads(chain_file.read_text(encoding="utf-8"))
    targets: dict[str, dict] = {}
    for row in chain["companies"]:
        if row.get("market") != "A":
            continue
        if args.only and row["symbol"] not in args.only:
            continue
        targets.setdefault(row["symbol"], {"name": row["name"], "node_ids": []})["node_ids"].append(
            row["node_id"]
        )
    symbols = list(targets)
    if args.limit:
        symbols = symbols[: args.limit]

    results, failures = {}, []
    for idx, sym in enumerate(symbols, 1):
        try:
            payload = fetch(to_em_code(sym))
            report_date, items = latest_products(payload)
            results[sym] = {
                "name": targets[sym]["name"],
                "node_ids": targets[sym]["node_ids"],
                "report_date": report_date,
                "items": items,
                "scope": (payload.get("zyfw") or [{}])[0].get("BUSINESS_SCOPE", "")[:400]
                if isinstance(payload.get("zyfw"), list) and payload.get("zyfw")
                else "",
            }
            top = items[0] if items else None
            print(
                f"[{idx}/{len(symbols)}] {sym} {targets[sym]['name']} "
                f"{report_date} 首位: {top['item'] if top else '-'} "
                f"{(top['ratio'] * 100) if top else 0:.1f}%"
            )
        except Exception as exc:
            failures.append({"symbol": sym, "error": str(exc)})
            print(f"[{idx}/{len(symbols)}] {sym} FAIL {exc}", file=sys.stderr)
        time.sleep(args.sleep)

    out_file.write_text(
        json.dumps(
            {
                "source": "eastmoney_f10_business_analysis",
                "url_tpl": URL,
                "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "count": len(results),
                "failures": failures,
                "data": results,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    patch = {}
    for sym, row in results.items():
        for node_id in row["node_ids"]:
            level, hits, ratio = suggest(node_id, row["items"], keywords)
            patch.setdefault(sym, {})[node_id] = {
                "suggested_evidence": level,
                "matched_ratio": ratio,
                "hits": hits,
                "report_date": row["report_date"],
                "reviewed": False,
            }
    patch_file.write_text(json.dumps(patch, ensure_ascii=False, indent=1), encoding="utf-8")

    solid = sum(1 for s in patch.values() for v in s.values() if v["suggested_evidence"] == "solid")
    print(f"\n完成 {len(results)} 家，失败 {len(failures)} 家；建议 solid {solid} 条（需人工确认）")
    print(f"原始: {out_file.name}  建议: {patch_file.name}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
