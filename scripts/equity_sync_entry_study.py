"""同步建仓边的前瞻收益检验（离线研究，不上页面）。

问题：关联页给「同步建仓」打了标，这个标有没有信息量？
做法：
- 试验组 = stock_peer 里 layer=holder 且 sync_flag=1 的股票对（两侧各算一个股票事件）；
- 对照组 = 同层 hold_periods>=2 但 sync_flag=0 的股票对（同持很久但进场时点不同步）；
- 时点 = since_period（两侧较晚的首次进入报告期）+ 45 天，取其后的第一个交易日收盘买入；
  持有 63 个交易日（约 3 个月），与上证指数同窗口比较，算超额；
- 45 天是给「季末 → 十大股东披露」留的滞后，避免用到披露前才有的信息。

用法（容器内）：
    docker cp scripts/equity_sync_entry_study.py tsp:/tmp/study.py
    docker exec tsp /app/.venv/bin/python /tmp/study.py
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from statistics import mean, median, pstdev

import polars as pl

DATA = Path("/app/data")
LAG_DAYS = 45
HOLD_BARS = 63
BENCH = "000001.SH"


def load_events(sync: int) -> list[dict]:
    """一对股票 → 两个股票事件（任一腿是北交所的跳过）。"""
    con = sqlite3.connect(DATA / "equity" / "graph.sqlite")
    rows = con.execute(
        """
        SELECT symbol_a, symbol_b, since_period, evidence, hold_periods FROM stock_peer
        WHERE layer = 'holder' AND sync_flag = ? AND hold_periods >= 2
          AND since_period IS NOT NULL
        """,
        (sync,),
    ).fetchall()
    con.close()
    events = []
    for a, b, since, evidence, held in rows:
        for sym, peer in ((a, b), (b, a)):
            if sym.endswith(".BJ"):
                continue
            events.append({
                "symbol": sym,
                "pair": f"{a}|{b}",
                "since": str(since),
                "same_ind": "同行业" in (evidence or ""),
                "held": held,
            })
    return events


def load_prices(symbols: set[str], start: date, end: date) -> pl.DataFrame:
    lf = pl.scan_parquet(str(DATA / "kline_daily_enriched" / "date=*" / "part.parquet"))
    return (
        lf.filter(
            pl.col("symbol").is_in(sorted(symbols))
            & (pl.col("date") >= start)
            & (pl.col("date") <= end)
        )
        .select(["symbol", "date", "close"])
        .collect()
    )


def load_bench(start: date, end: date) -> pl.DataFrame:
    lf = pl.scan_parquet(str(DATA / "kline_index_enriched" / "date=*" / "part.parquet"))
    return (
        lf.filter(
            (pl.col("symbol") == BENCH)
            & (pl.col("date") >= start)
            & (pl.col("date") <= end)
        )
        .select(["date", "close"])
        .unique(subset=["date"])
        .sort("date")
        .collect()
    )


def stats(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    m = mean(xs)
    sd = pstdev(xs) if len(xs) > 1 else 0.0
    t = m / (sd / len(xs) ** 0.5) if sd else 0.0
    return {
        "n": len(xs),
        "mean": round(m * 100, 2),
        "median": round(median(xs) * 100, 2),
        "hit": round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1),
        "t": round(t, 2),
    }


def run() -> dict:
    groups = {"sync": load_events(1), "control": load_events(0)}
    symbols = {e["symbol"] for g in groups.values() for e in g}
    min_since = min(date.fromisoformat(e["since"]) for g in groups.values() for e in g)
    start = min_since - timedelta(days=5)
    end = date.today()

    px = load_prices(symbols, start, end)
    bench = load_bench(start, end)
    cal = bench["date"].to_list()
    idx_close = dict(zip(cal, bench["close"].to_list()))
    pos = {d: i for i, d in enumerate(cal)}

    series: dict[str, list[tuple[date, float]]] = {
        s[0] if isinstance(s, tuple) else s: sorted(
            zip(g["date"].to_list(), g["close"].to_list())
        )
        for s, g in px.group_by("symbol")
    }

    out: dict[str, list[dict]] = {}
    for name, events in groups.items():
        rows = []
        for e in events:
            target = date.fromisoformat(e["since"]) + timedelta(days=LAG_DAYS)
            bars = series.get(e["symbol"], [])
            entry_i = next((i for i, (d, _) in enumerate(bars) if d >= target), None)
            if entry_i is None:
                continue
            entry_d, entry_px = bars[entry_i]
            gi = pos.get(entry_d)
            if gi is None or gi + HOLD_BARS >= len(cal):
                continue
            exit_d = cal[gi + HOLD_BARS]
            window = [p for d, p in bars if entry_d <= d <= exit_d]
            if len(window) < 5 or not entry_px:
                continue
            stock_ret = window[-1] / entry_px - 1
            bench_ret = idx_close[exit_d] / idx_close[entry_d] - 1
            rows.append({
                **e,
                "year": e["since"][:4],
                "entry": str(entry_d),
                "exit": str(exit_d),
                "ret": round(stock_ret, 4),
                "excess": round(stock_ret - bench_ret, 4),
            })
        out[name] = rows

    summary = {}
    for name, rows in out.items():
        by_pair: dict[str, list[float]] = {}
        for r in rows:
            by_pair.setdefault(r["pair"], []).append(r["excess"])
        summary[name] = {
            "events": stats([r["excess"] for r in rows]),
            "pairs": stats([mean(v) for v in by_pair.values()]),
            "by_year": {
                y: stats([r["excess"] for r in rows if r["year"] == y])
                for y in sorted({r["year"] for r in rows})
            },
        }

    # 同一季度进场的股票高度同涨同跌，t 值按季度聚类，别用个股事件硬算
    def quarter(d: str) -> str:
        y, m = int(d[:4]), int(d[5:7])
        return f"{y}Q{(m - 1) // 3 + 1}"

    by_q: dict[str, dict[str, list[float]]] = {}
    for name, rows in out.items():
        for r in rows:
            by_q.setdefault(quarter(r["since"]), {"sync": [], "control": []})[name].append(r["excess"])
    q_rows, spreads = [], []
    for q in sorted(by_q):
        s_m = mean(by_q[q]["sync"]) if by_q[q]["sync"] else None
        c_m = mean(by_q[q]["control"]) if by_q[q]["control"] else None
        q_rows.append({
            "quarter": q,
            "n_sync": len(by_q[q]["sync"]),
            "sync": round(s_m * 100, 2) if s_m is not None else None,
            "n_ctrl": len(by_q[q]["control"]),
            "ctrl": round(c_m * 100, 2) if c_m is not None else None,
            "spread": round((s_m - c_m) * 100, 2) if s_m is not None and c_m is not None else None,
        })
        # 单季任一组样本 <10 的季度不参与均值（4 只股票的一季能造出 ±25pp 的假差）
        if s_m is not None and c_m is not None and len(by_q[q]["sync"]) >= 10 and len(by_q[q]["control"]) >= 10:
            spreads.append(s_m - c_m)
    q_stats = stats(spreads)
    q_stats["note"] = "季度等权：每季 sync 均值 - control 均值，再对季度序列求均值/t"

    # 分组切：同行业同步 / 跨行业同步；长同持（≥8 期）/ 短同持
    def cut_spread(pred) -> dict:
        by_q2: dict[str, dict[str, list[float]]] = {}
        for pname, rows in out.items():
            for r in rows:
                if pname == "sync" and not pred(r):
                    continue
                by_q2.setdefault(quarter(r["since"]), {"sync": [], "control": []})[pname].append(r["excess"])
        sp = []
        for q in by_q2:
            a, b = by_q2[q]["sync"], by_q2[q]["control"]
            if len(a) >= 10 and len(b) >= 10:
                sp.append(mean(a) - mean(b))
        return stats(sp)

    cuts = {
        "sync_same_industry": cut_spread(lambda r: r["same_ind"]),
        "sync_cross_industry": cut_spread(lambda r: not r["same_ind"]),
        "sync_held_ge8": cut_spread(lambda r: r["held"] >= 8),
        "sync_held_lt8": cut_spread(lambda r: r["held"] < 8),
    }

    result = {
        "cuts": cuts,
        "quarter_spread": q_stats,
        "quarters": q_rows,
        "lag_days": LAG_DAYS,
        "hold_bars": HOLD_BARS,
        "bench": BENCH,
        "summary": summary,
        "samples": {k: v[:5] for k, v in out.items()},
    }
    (DATA / "research").mkdir(exist_ok=True)
    (DATA / "research" / "sync_entry_study.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    pl.DataFrame(out["sync"]).write_csv(DATA / "research" / "sync_entry_events.csv")
    return result


if __name__ == "__main__":
    print(json.dumps(run()["summary"], ensure_ascii=False, indent=2))
