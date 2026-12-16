"""P3-1e：回售价格解析与折价观察。

在容器内运行（需同时放入 P3-1d-1 / P3-1d-4 / P3-1c 脚本）：

    docker cp scripts/p3_1d_1_downward_actual.py tsp:/tmp/
    docker cp scripts/p3_1d_4_put.py tsp:/tmp/
    docker cp scripts/p3_1c_clause_event_audit.py tsp:/tmp/
    docker cp scripts/p3_1e_put_price.py tsp:/tmp/
    docker exec -e DATA_DIR=/app/data -e PYTHONPATH=/app/backend tsp \
        /app/.venv/bin/python /tmp/p3_1e_put_price.py \
        --start 2023-08-21 --end 2026-12-16 \
        --out /tmp/p3_1e_put_price.json

口径：

- 从回售公告正文用 ``pdftotext`` 抽取，价格正则兼容 “元/张” 与 “元人民币/张”。
- 以完整“回售公告/可选择回售公告”为主；某只券没有可解析完整公告时，回退到提示性公告。
- 同一券同一回售申报期起点聚为一个事件，保留最早公告；不再把同一券的所有年度回售混成一个事件。
- 二级价格用公告日次一交易日收盘；折价 = 回售价 / T+1 收盘 - 1。
- 只有 T+1 信号日仍在回售申报期内且折价为正时，才标记为 ``actionable``。
- 成本按双边 0.1% 扣减；年化按“信号日到回售资金到账日”的自然日折算，仅作量级参考。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from statistics import mean, median
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import httpx  # noqa: E402

from app.config import settings  # noqa: E402
from app.services import convertible_bond_backtest as bt  # noqa: E402
from p3_1c_clause_event_audit import _category  # noqa: E402
from p3_1d_1_downward_actual import (  # noqa: E402
    COST_ROUND_TRIP,
    _eligible,
    _load_panel,
    _signal_row,
)
import p3_1d_4_put as p4  # noqa: E402

_DATE = r"(20\d{2})年(\d{1,2})月(\d{1,2})日"
_PRICE_RE = re.compile(r"回售价格[：:为是]?(.{0,90}?)元(?:人民币)?/张")
_PERIOD_RE = re.compile(
    r"回售(?:申报期|申报时间|期)[：:为是]?" + _DATE + r"至" + _DATE
)
_PERIOD_SAME_YEAR_RE = re.compile(
    r"回售(?:申报期|申报时间|期)[：:为是]?" + _DATE + r"至(\d{1,2})月(\d{1,2})日"
)
_PAY_RE = re.compile(
    r"(?:回售资金|回售款|投资者回售资金)(?:发放日|到账日)[：:为是]?" + _DATE
)
_BAD_TITLE = (
    "风险", "评级", "违约", "关注", "终止上市", "暂停转股", "停止交易",
    "结果", "期满", "结束", "完成", "摘牌", "核查意见", "更正", "申报情况",
)


def _db_path() -> Path:
    return Path(settings.data_dir) / "convertible_bond" / "cb.db"


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _date(value: tuple[str, str, str]) -> str:
    return f"{int(value[0]):04d}-{int(value[1]):02d}-{int(value[2]):02d}"


def parse_price(text: str) -> float | None:
    match = _PRICE_RE.search(_compact(text))
    if not match:
        return None
    nums = re.findall(r"[0-9]+(?:\.[0-9]+)?", match.group(1))
    return float(nums[-1]) if nums else None


def parse_period(text: str) -> tuple[str | None, str | None]:
    compact = _compact(text)
    match = _PERIOD_RE.search(compact)
    if match:
        return _date(match.groups()[:3]), _date(match.groups()[3:])
    match = _PERIOD_SAME_YEAR_RE.search(compact)
    if match:
        return _date(match.groups()[:3]), _date((match.group(1), match.group(4), match.group(5)))
    return None, None


def parse_pay(text: str) -> str | None:
    match = _PAY_RE.search(_compact(text))
    return _date(match.groups()) if match else None


def _extract(aid: str, url: str) -> str:
    pdf_path = Path("/tmp/put_pdf") / f"{aid}.pdf"
    text_path = Path("/tmp/put_text") / f"{aid}.txt"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    text_path.parent.mkdir(parents=True, exist_ok=True)
    if not text_path.exists():
        if not pdf_path.exists() or pdf_path.stat().st_size < 1000:
            resp = httpx.get(url, timeout=30.0, follow_redirects=True)
            resp.raise_for_status()
            pdf_path.write_bytes(resp.content)
        proc = subprocess.run(
            ["pdftotext", "-layout", str(pdf_path), "-"],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError("pdftotext_failed")
        text = proc.stdout.decode("utf-8", errors="ignore").strip()
        if not text:
            raise RuntimeError("pdf_text_empty")
        text_path.write_text(text, encoding="utf-8")
    return text_path.read_text(encoding="utf-8")


def _parse_one(item: dict[str, Any]) -> dict[str, Any]:
    try:
        text = _extract(item["announcement_id"], item["pdf_url"])
    except Exception as exc:  # noqa: BLE001
        return {
            "code": item["code"],
            "announcement_id": item["announcement_id"],
            "title": item["title"],
            "date": (item["publish_time"] or "")[:10],
            "error": str(exc)[:80],
        }
    start, end = parse_period(text)
    return {
        "code": item["code"],
        "announcement_id": item["announcement_id"],
        "title": item["title"],
        "date": (item["publish_time"] or "")[:10],
        "price": parse_price(text),
        "period_start": start,
        "period_end": end,
        "pay_date": parse_pay(text),
        "text_len": len(text),
    }


def _load_announcements() -> tuple[list[dict[str, Any]], list[dict[str, Any]], Counter]:
    with sqlite3.connect(_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        announcements = [dict(r) for r in conn.execute(
            "SELECT announcement_id, bond_code, stock_code, stock_name, title, "
            "publish_time, pdf_url FROM cb_announcement_raw "
            "WHERE title LIKE '%回售%' ORDER BY publish_time"
        )]
        meta = {
            row["code"]: dict(row)
            for row in conn.execute("SELECT code, list_date, delist_date FROM cb_instruments")
        }
    instruments = [
        {**item, "list_date": meta.get(code, {}).get("list_date"),
         "delist_date": meta.get(code, {}).get("delist_date")}
        for code, item in bt._load_instruments().items()
    ]
    puts = [
        item for item in announcements
        if _category(item["title"]) == "put" and item.get("pdf_url")
    ]
    mapped, reasons = p4._map_put_announcements(instruments, puts)
    return mapped, puts, reasons


def _is_full_notice(title: str) -> bool:
    return "提示" not in title and not any(word in title for word in _BAD_TITLE)


def _is_prompt_notice(title: str) -> bool:
    return "提示" in title and not any(word in title for word in _BAD_TITLE)


def run(start: str, end: str, cost: float) -> dict[str, Any]:
    mapped, puts, mapping_reasons = _load_announcements()
    full = [item for item in mapped if _is_full_notice(item["title"])]
    # 先解析完整公告；对没有可解析完整公告的券，再用提示性公告兜底。
    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(_parse_one, item) for item in full]
        for future in as_completed(futures):
            rows.append(future.result())
    codes_full = {
        row["code"] for row in rows
        if row.get("price") and row.get("period_end")
    }
    fallback = [
        item for item in mapped
        if item["code"] not in codes_full and _is_prompt_notice(item["title"])
    ]
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(_parse_one, item) for item in fallback]
        for future in as_completed(futures):
            rows.append(future.result())

    # 同一回售申报期只保留最早公告，避免提示性公告重复。
    clusters: dict[tuple[str, str], dict[str, Any]] = {}
    for row in sorted(rows, key=lambda x: (x.get("date") or "", x.get("code") or "")):
        if not row.get("price") or not row.get("period_start") or not row.get("period_end"):
            continue
        clusters.setdefault((row["code"], row["period_start"]), row)
    events = sorted(clusters.values(), key=lambda x: (x["period_start"], x["code"]))

    panel, _, _ = _load_panel(start, end)
    eligible = _eligible(panel)
    no_signal = 0
    for event in events:
        signal = _signal_row(eligible, event["code"], event["date"], True)
        if not signal:
            event["error"] = "no_signal"
            no_signal += 1
            continue
        event["signal"] = signal["td"].isoformat()
        event["close"] = float(signal["close"])
        event["discount"] = event["price"] / event["close"] - 1
        event["net_after_cost"] = event["discount"] - cost
        event["actionable"] = bool(
            event["signal"] <= event["period_end"] and event["discount"] > 0
        )
        if event.get("pay_date"):
            days = (date.fromisoformat(event["pay_date"]) - date.fromisoformat(event["signal"])).days
            event["holding_days"] = days
            event["annualized_net"] = event["net_after_cost"] / days * 365 if days > 0 else None

    priced = [event for event in events if event.get("discount") is not None]
    discounts = [event["discount"] for event in priced]
    positive = [event for event in priced if event["discount"] > 0]
    yearly: dict[str, dict[str, Any]] = {}
    for year in ("2023", "2024", "2025", "2026"):
        subset = [event["discount"] for event in priced if event["date"][:4] == year]
        if subset:
            yearly[year] = {
                "n": len(subset),
                "median_discount": median(subset),
                "mean_discount": mean(subset),
                "positive": sum(1 for value in subset if value > 0),
            }

    thresholds = {
        "gt_0": sum(1 for value in discounts if value > 0),
        "gt_0.1pct": sum(1 for value in discounts if value > 0.001),
        "gt_0.2pct": sum(1 for value in discounts if value > 0.002),
        "gt_0.3pct": sum(1 for value in discounts if value > 0.003),
        "gt_0.4pct": sum(1 for value in discounts if value > 0.004),
    }
    return {
        "meta": {
            "start": start,
            "end": end,
            "cost_round_trip": cost,
            "price_source": "cninfo_pdf_pdftotext",
            "entry": "T+1 close",
        },
        "data_quality": {
            "put_announcements": len(puts),
            "mapped_announcements": len(mapped),
            "mapping_reasons": dict(mapping_reasons),
            "full_notices": len(full),
            "fallback_prompts": len(fallback),
            "cycles": len(events),
            "priced_cycles": len(priced),
            "no_signal": no_signal,
            "pay_date_parsed": sum(1 for event in priced if event.get("pay_date")),
            "unique_codes": len({event["code"] for event in events}),
        },
        "discount": {
            "n": len(priced),
            "median": median(discounts),
            "mean": mean(discounts),
            "positive": len(positive),
            "actionable": sum(1 for event in priced if event.get("actionable")),
            "thresholds": thresholds,
            "yearly": yearly,
        },
        "positive_events": positive,
        "events": events,
        "notes": [
            "完整公告优先；没有可解析完整公告时才回退提示性公告。",
            "同一券可有多轮回售，按申报期起点聚为多个事件，不再只取每券最早一条。",
            "折价是回售价相对 T+1 收盘的静态空间，未计信用风险、流动性、申报失败和价格冲击。",
            "只有折价为正且 T+1 仍在申报期内才标记 actionable；本样本 actionable 仅 8 条。",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2023-08-21")
    parser.add_argument("--end", default="2026-12-16")
    parser.add_argument("--out", default="/tmp/p3_1e_put_price.json")
    args = parser.parse_args()

    result = run(args.start, args.end, COST_ROUND_TRIP)
    output = Path(args.out)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    quality = result["data_quality"]
    discount = result["discount"]
    print(
        f"cycles={quality['cycles']} priced={quality['priced_cycles']} "
        f"no_signal={quality['no_signal']} positive={discount['positive']} "
        f"actionable={discount['actionable']}"
    )
    print(
        f"discount median={discount['median']:.2%} mean={discount['mean']:.2%} "
        f"thresholds={discount['thresholds']}"
    )
    print(f"json={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
