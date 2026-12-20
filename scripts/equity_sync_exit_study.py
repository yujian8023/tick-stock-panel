"""同步退出（同一股东同一季从多只股票前十大消失）的前瞻收益检验（离线研究，不上页面）。

问题：入场前给「同步建仓」打了标，回测没超额。反向的「同步撤退」有没有信息量？
做法：
- 事件源 = holder_tenure：某个股东对某只股票的 last_period < 最新报告期，即已退出；
  只看 产业资本 / 个人 / 国资（industrial、person、gov），
  资管产品、QFII、通道（港股通/结算）的进出多是指数调仓与托管口径，先剔除；
  且要求该股东在这只股票上至少待过 4 期，避免一日游噪声。
- 试验组 = 同一股东在同一个 last_period 从 >=2 只股票退出（同步撤退）；
- 对照组 = 同一批股东里，同一季只从 1 只股票退出（单只撤退）；
- 时点 = 退出后那一期报告（first absent period）的公告日 notice_date，
  取其后第一个交易日收盘，持有 63 个交易日，与上证指数同窗口比较算超额。
  用真实公告日，而不是拍一个 45 天滞后。
- t 值按退出季度聚类（同季退出的股票高度同涨同跌）。

用法（容器内）：
    docker cp scripts/equity_sync_exit_study.py tsp:/tmp/study.py
    docker exec tsp /app/.venv/bin/python /tmp/study.py
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from statistics import mean, median, pstdev

import polars as pl

DATA = Path("/app/data")
HOLD_BARS = 63
BENCH = "000001.SH"
TYPES = ("industrial", "person", "gov")
MIN_PERIODS = 4
MIN_LEG = 10  # 单季每组最少样本


def load_exits() -> tuple[list[dict], list[dict]]:
    """返回 (同步退出事件, 单只退出事件)。"""
    con = sqlite3.connect(DATA / "equity" / "graph.sqlite")
    tenure = pl.read_database(
        "SELECT node_key, symbol, first_period, last_period, periods FROM holder_tenure",
        con,
    )
    nodes = pl.read_database("SELECT node_key, node_type FROM holder_node", con)
    con.close()

    latest = tenure["last_period"].max()
    ex = (
        tenure.join(nodes, on="node_key", how="left")
        .filter(
            (pl.col("last_period") < latest)
            & (pl.col("periods") >= MIN_PERIODS)
            & pl.col("node_type").is_in(TYPES)
        )
    )
    # 同一股东同一季的退出只数
    leg = ex.group_by(["node_key", "last_period"]).agg(
        pl.len().alias("legs"), pl.col("symbol").alias("symbols")
    )
    cnt = {(r["node_key"], r["last_period"]): r["legs"] for r in leg.iter_rows(named=True)}
    meta = {r["node_key"]: r["node_type"] for r in nodes.iter_rows(named=True)}

    synced, solo = [], []
    for r in ex.iter_rows(named=True):
        legs = cnt[(r["node_key"], r["last_period"])]
        item = {
            "symbol": r["symbol"],
            "node": r["node_key"],
            "node_type": meta.get(r["node_key"]),
            "last_period": str(r["last_period"])[:10],
            "first_period": str(r["first_period"])[:10],
            "held": r["periods"],
            "legs": legs,
        }
        (synced if legs >= 2 else solo).append(item)
    return synced, solo


def load_periods_and_notice() -> tuple[dict[str, list[str]], dict[tuple[str, str], str]]:
    df = pl.read_parquet(DATA / "financials" / "holders" / "part.parquet").select(
        ["symbol", "period_end", "notice_date"]
    )
    df = df.filter(pl.col("notice_date").is_not_null())
    periods: dict[str, list[str]] = {}
    for s, g in df.group_by("symbol"):
        periods[s[0] if isinstance(s, tuple) else s] = sorted(
            {str(v)[:10] for v in g["period_end"].to_list()}
        )
    notice = (
        df.group_by(["symbol", "period_end"])
        .agg(pl.col("notice_date").min().alias("d"))
        .to_dicts()
    )
    notice_map = {(r["symbol"], str(r["period_end"])[:10]): str(r["d"])[:10] for r in notice}
    return periods, notice_map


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
    synced, solo = load_exits()
    periods, notice_map = load_periods_and_notice()

    events: dict[str, list[dict]] = {"sync": [], "solo": []}
    for name, rows in (("sync", synced), ("solo", solo)):
        for r in rows:
            # sqlite Date 列读出来是 datetime.date，报告期序列是字符串，统一成 ISO
            sym, last = r["symbol"], r["last_period"][:10]
            nxt = next((p for p in periods.get(sym, []) if p > last), None)
            if not nxt:
                continue
            nd = notice_map.get((sym, nxt))
            if not nd:
                continue
            events[name].append({**r, "notice": nd, "absent_period": nxt})

    symbols = {e["symbol"] for g in events.values() for e in g}
    start = date.fromisoformat(min(e["notice"] for g in events.values() for e in g))
    end = date.today()
    px = load_prices(symbols, start, end)
    bench = load_bench(start, end)
    cal = bench["date"].to_list()
    idx = dict(zip(cal, bench["close"].to_list()))
    pos = {d: i for i, d in enumerate(cal)}
    series = {
        (s[0] if isinstance(s, tuple) else s): sorted(zip(g["date"].to_list(), g["close"].to_list()))
        for s, g in px.group_by("symbol")
    }

    out: dict[str, list[dict]] = {}
    for name, evs in events.items():
        rows = []
        for e in evs:
            target = date.fromisoformat(e["notice"])
            bars = series.get(e["symbol"], [])
            i = next((k for k, (d, _) in enumerate(bars) if d >= target), None)
            if i is None:
                continue
            entry_d, entry_px = bars[i]
            gi = pos.get(entry_d)
            if gi is None or gi + HOLD_BARS >= len(cal) or not entry_px:
                continue
            exit_d = cal[gi + HOLD_BARS]
            window = [p for d, p in bars if entry_d <= d <= exit_d]
            if len(window) < 5:
                continue
            stock = window[-1] / entry_px - 1
            # 退出前 3 个月的涨跌：检查「同步撤退」是不是发生在已经涨过的票上
            j = max(0, i - HOLD_BARS)
            prev_ret = entry_px / bars[j][1] - 1 if bars[j][1] else None
            b = idx[exit_d] / idx[entry_d] - 1
            rows.append({
                **e,
                "quarter": e["last_period"][:4] + "Q" + str((int(e["last_period"][5:7]) - 1) // 3 + 1),
                "entry": str(entry_d),
                "exit": str(exit_d),
                "excess": round(stock - b, 4),
                "prev_ret": round(prev_ret, 4) if prev_ret is not None else None,
            })
        out[name] = rows

    summary = {k: stats([r["excess"] for r in v]) for k, v in out.items()}
    prev = {
        k: stats([r["prev_ret"] for r in v if r["prev_ret"] is not None])
        for k, v in out.items()
    }

    by_q: dict[str, dict[str, list[float]]] = {}
    for name, rows in out.items():
        for r in rows:
            by_q.setdefault(r["quarter"], {"sync": [], "solo": []})[name].append(r["excess"])
    q_rows, spreads = [], []
    for q in sorted(by_q):
        a, b = by_q[q]["sync"], by_q[q]["solo"]
        am = mean(a) if a else None
        bm = mean(b) if b else None
        q_rows.append({
            "quarter": q,
            "n_sync": len(a),
            "sync": round(am * 100, 2) if am is not None else None,
            "n_solo": len(b),
            "solo": round(bm * 100, 2) if bm is not None else None,
            "spread": round((am - bm) * 100, 2) if am is not None and bm is not None else None,
        })
        if am is not None and bm is not None and len(a) >= MIN_LEG and len(b) >= MIN_LEG:
            spreads.append(am - bm)
    q_stats = stats(spreads)
    q_stats["note"] = "季度等权：每季 sync 均值 - solo 均值，再对季度序列求均值/t"

    def cut(pred) -> dict:
        g2: dict[str, dict[str, list[float]]] = {}
        for name, rows in out.items():
            for r in rows:
                if name == "sync" and not pred(r):
                    continue
                g2.setdefault(r["quarter"], {"sync": [], "solo": []})[name].append(r["excess"])
        sp = []
        for q in g2:
            a, b = g2[q]["sync"], g2[q]["solo"]
            if len(a) >= MIN_LEG and len(b) >= MIN_LEG:
                sp.append(mean(a) - mean(b))
        return stats(sp)

    result = {
        "summary": summary,
        "prev_return": prev,
        "quarter_spread": q_stats,
        "quarters": q_rows,
        "cuts": {
            "sync_industrial": cut(lambda r: r["node_type"] == "industrial"),
            "sync_person": cut(lambda r: r["node_type"] == "person"),
            "sync_held_ge8": cut(lambda r: r["held"] >= 8),
            "sync_held_lt8": cut(lambda r: r["held"] < 8),
        },
        "hold_bars": HOLD_BARS,
        "bench": BENCH,
        "universe": {"types": list(TYPES), "min_periods": MIN_PERIODS, "min_leg": MIN_LEG},
        "samples": {k: v[:5] for k, v in out.items()},
    }
    (DATA / "research").mkdir(exist_ok=True)
    (DATA / "research" / "sync_exit_study.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    pl.DataFrame(out["sync"]).write_csv(DATA / "research" / "sync_exit_events.csv")
    return result


if __name__ == "__main__":
    r = run()
    print(json.dumps({"summary": r["summary"], "prev": r["prev_return"],
                      "q": r["quarter_spread"], "cuts": r["cuts"]},
                     ensure_ascii=False, indent=2))
