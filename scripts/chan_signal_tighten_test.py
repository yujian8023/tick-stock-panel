"""缠论信号口径收紧 —— 上证顶底识别力对比（旧口径 vs 收紧后）。

目的：P4 收紧 1买 / 中枢突破 / 底部笔 三条信号前，先量化收紧是否真的提升精度。

真值口径：上证收盘价 5% ZigZag 转折点（与 P1 回测一致）。
评价口径（K=5 交易日）：
- cover   ：真底中有多少被信号 ±K 日覆盖（召回）
- hit     ：信号中有多少在 ±K 日内确有真底（命中率）
- precise ：信号落在真底 ±1 日内（精度）
- ret20   ：信号日后 20 个交易日收益均值 / 胜率

三组口径：
- v1（现状）：底分型+末笔向下 / 收盘上穿中枢上沿 / 向上笔起点贴近 60 日低点
- v2（收紧）：v1 + 收盘距 60 日低点 ≤5% 且未跌破分型低点 /
             突破幅度 ≥1% / 向上笔起点贴近低点 + 已涨 ≥2% 且笔长 ≥3 根

运行（容器内）：
    docker exec -w /app tsp /app/.venv/bin/python /app/data/chan_signal_tighten_test.py \
        --symbol 000001.SH --start 2016-01-01 --step 3
"""

from __future__ import annotations

import argparse
import glob
import json
from datetime import date

import polars as pl
from czsc import CZSC, Freq, format_standard_kline as fsk

ZIGZAG_PCT = 0.05
K = 5


def load_index(symbol: str, since: date, data_dir: str = "/app/data", source: str = "index") -> pl.DataFrame:
    base = "kline_index_daily" if source == "index" else "kline_daily"
    frames = []
    for p in sorted(glob.glob(f"{data_dir}/{base}/date=*/part.parquet")):
        d = p.split("date=")[1].split("/")[0]
        if d < since.isoformat():
            continue
        df = pl.read_parquet(p).filter(pl.col("symbol") == symbol)
        if df.height:
            # 个股分区里 volume 等列存在 Int64/Float64 混排，先逐帧归一再拼接
            df = df.select([
                pl.col("symbol"),
                pl.col("date"),
                pl.col("open").cast(pl.Float64),
                pl.col("high").cast(pl.Float64),
                pl.col("low").cast(pl.Float64),
                pl.col("close").cast(pl.Float64),
                pl.col("volume").cast(pl.Float64),
                pl.col("amount").cast(pl.Float64),
            ])
            frames.append(df)
    if not frames:
        return pl.DataFrame()
    raw = pl.concat(frames).sort("date")
    return raw.with_columns([
        pl.col("date").cast(pl.Datetime("us")).alias("dt"),
        pl.col("volume").cast(pl.Float64).alias("vol"),
        pl.col("amount").cast(pl.Float64),
    ]).sort("dt")


def zigzag(px: list[float], pct: float) -> list[tuple[int, str]]:
    """简单 ZigZag：反向波动超过 pct 确认转折，返回 [(索引, 'peak'|'trough')]。"""
    if len(px) < 3:
        return []
    piv: list[tuple[int, str]] = []
    dir_up: bool | None = None
    last_idx, last_px = 0, px[0]
    for i in range(1, len(px)):
        if dir_up is None:
            if px[i] >= last_px * (1 + pct):
                dir_up, last_idx, last_px = True, i, px[i]
                piv.append((0, "trough"))
            elif px[i] <= last_px * (1 - pct):
                dir_up, last_idx, last_px = False, i, px[i]
                piv.append((0, "peak"))
        elif dir_up:
            if px[i] > last_px:
                last_px, last_idx = px[i], i
            elif px[i] <= last_px * (1 - pct):
                piv.append((last_idx, "peak"))
                dir_up, last_px, last_idx = False, px[i], i
        else:
            if px[i] < last_px:
                last_px, last_idx = px[i], i
            elif px[i] >= last_px * (1 + pct):
                piv.append((last_idx, "trough"))
                dir_up, last_px, last_idx = True, px[i], i
    return piv


def evaluate(sig_idx: list[int], piv_idx: list[int], closes: list[float]) -> dict:
    if not piv_idx:
        return {"n": len(sig_idx)}
    cover = sum(1 for p in piv_idx if any(abs(s - p) <= K for s in sig_idx)) / len(piv_idx)
    if not sig_idx:
        return {"n": 0, "cover": round(cover, 4)}
    hit = sum(1 for s in sig_idx if any(abs(s - p) <= K for p in piv_idx)) / len(sig_idx)
    prec = sum(1 for s in sig_idx if any(abs(s - p) <= 1 for p in piv_idx)) / len(sig_idx)
    rets = [
        closes[s + 20] / closes[s] - 1
        for s in sig_idx
        if s + 20 < len(closes)
    ]
    out = {
        "n": len(sig_idx),
        "cover": round(cover, 4),
        "hit": round(hit, 4),
        "precise": round(prec, 4),
    }
    if rets:
        out["ret20"] = round(sum(rets) / len(rets), 4)
        out["win20"] = round(sum(1 for r in rets if r > 0) / len(rets), 3)
    return out


def run(symbol: str, start: date, step: int, warmup_days: int = 250, source: str = "index") -> dict:
    since = date(start.year - 1, start.month, 1)
    g = load_index(symbol, since, source=source)
    if g.height < warmup_days + 30:
        raise SystemExit(f"数据不足: {g.height} 根")

    closes = [float(x) for x in g["close"]]
    lows = [float(x) for x in g["low"]]
    highs = [float(x) for x in g["high"]]
    dates = [x.date().isoformat() for x in g["dt"]]
    pdf = g.to_pandas()
    std_all = fsk(pdf, freq=Freq.D)  # 只格式化一次, 循环内切片, 避免重复转换

    piv = zigzag(closes, ZIGZAG_PCT)
    troughs = [i for i, k in piv if k == "trough"]
    peaks = [i for i, k in piv if k == "peak"]

    start_idx = next((i for i, d in enumerate(dates) if d >= start.isoformat()), None)
    if start_idx is None:
        raise SystemExit("起始日超出数据范围")

    sig = {
        "buy1_v1": [], "buy1_v2": [], "buy1_v3": [], "buy1_v4": [],
        "break_v1": [], "break_v2": [], "break_v3": [],
        "bottom_v1": [], "bottom_v2": [], "bottom_v3": [],
    }
    for i in range(start_idx, g.height, step):
        c = CZSC(std_all[: i + 1])
        if not c.bi_list:
            continue
        close = closes[i]
        low60 = min(lows[max(0, i - 59): i + 1])
        prev_close = closes[i - 1] if i >= 1 else None
        bi = c.bi_list[-1]
        bi_dir = bi.direction.value if hasattr(bi.direction, "value") else str(bi.direction)
        bi_a = float(bi.fx_a.fx)
        fx_mark, fx_low = None, None
        if c.fx_list:
            f = c.fx_list[-1]
            fx_mark = f.mark.value if hasattr(f.mark, "value") else str(f.mark)
            fx_low = float(f.fx)
        zg = float(getattr(c.zs_list[-1], "zg", 0)) if c.zs_list else None

        # ── v1 现状 ──
        if fx_mark == "底分型" and bi_dir == "向下":
            sig["buy1_v1"].append(i)
        if zg and prev_close is not None and close > zg and prev_close <= zg:
            sig["break_v1"].append(i)
        if bi_dir == "向上" and bi_a <= low60 * 1.02:
            sig["bottom_v1"].append(i)

        # ── v2 收紧 ──
        if (
            fx_mark == "底分型" and bi_dir == "向下"
            and close <= low60 * 1.05
            and fx_low is not None and close >= fx_low
        ):
            sig["buy1_v2"].append(i)
        if zg and prev_close is not None and close > zg * 1.01 and prev_close <= zg:
            sig["break_v2"].append(i)
        if (
            bi_dir == "向上" and bi_a <= low60 * 1.02
            and close >= bi_a * 1.02 and len(bi.bars) >= 3
        ):
            sig["bottom_v2"].append(i)

        # ── 补充变体（找精度/覆盖的平衡点）──
        if (fx_mark == "底分型" and bi_dir == "向下" and close <= low60 * 1.03
                and fx_low is not None and close >= fx_low * 1.005):
            sig["buy1_v3"].append(i)
        if (fx_mark == "底分型" and bi_dir == "向下" and close <= low60 * 1.05
                and fx_low is not None and close >= fx_low * 1.01):
            sig["buy1_v4"].append(i)
        if zg and prev_close is not None and close > zg * 1.005 and prev_close <= zg:
            sig["break_v3"].append(i)
        if (bi_dir == "向上" and bi_a <= low60 * 1.02
                and close >= bi_a * 1.03 and len(bi.bars) >= 5):
            sig["bottom_v3"].append(i)

    return {
        "symbol": symbol,
        "start": start.isoformat(),
        "step": step,
        "samples": (g.height - start_idx) // step,
        "truth": {"zigzag_pct": ZIGZAG_PCT, "peaks": len(peaks), "troughs": len(troughs)},
        "signals": {k: evaluate(v, troughs, closes) for k, v in sig.items()},
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="000001.SH")
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--step", type=int, default=3)
    ap.add_argument("--out", default="/app/data/chan_signal_tighten.json")
    ap.add_argument("--source", choices=["index", "stock"], default="index")
    args = ap.parse_args()
    res = run(args.symbol, date.fromisoformat(args.start), args.step, source=args.source)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
