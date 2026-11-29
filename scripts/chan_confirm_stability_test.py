"""缠论「确认后不回改」口径验证 / 信号质量对比（上证指数）。

目的：
1. 验证 confirmed 口径（笔取 bi_list[-2]、中枢取 zs_list[-2]）在历史上是否真的不回改；
2. 对比 raw（现状，末笔/末中枢）与 confirmed 两条口径的 1买/中枢突破信号质量，
   给「形成后不再回改」改造提供数据依据。

口径：
- raw       ：末笔 bi_list[-1] + 末中枢 zs_list[-1]（现状 recognizer.py 的口径）
- confirmed ：倒数第二笔 bi_list[-2] + 倒数第二中枢 zs_list[-2]

运行（容器内）：
    docker exec -w /app tsp /app/.venv/bin/python /app/data/chan_confirm_stability_test.py \
        --symbol 000001.SH --start 2016-01-01 --step 3

作者: 豆包  日期: 2026-11-29
"""

from __future__ import annotations

import argparse
import glob
import json
from datetime import date

import polars as pl
from czsc import CZSC, Freq, format_standard_kline as fsk


def load_index(symbol: str, since: date, data_dir: str = "/app/data") -> pl.DataFrame:
    """读指数日线（kline_index_daily 分区），按 symbol 过滤并按日期排序。"""
    frames = []
    for p in sorted(glob.glob(f"{data_dir}/kline_index_daily/date=*/part.parquet")):
        d = p.split("date=")[1].split("/")[0]
        if d < since.isoformat():
            continue
        df = pl.read_parquet(p)
        df = df.filter(pl.col("symbol") == symbol)
        if df.height:
            frames.append(df)
    if not frames:
        return pl.DataFrame()
    raw = pl.concat(frames).sort("date")
    return raw.with_columns([
        pl.col("date").cast(pl.Datetime("us")).alias("dt"),
        pl.col("volume").cast(pl.Float64).alias("vol"),
        pl.col("amount").cast(pl.Float64),
    ]).sort("dt")


def _bi_state(b) -> dict:
    return {
        "a_dt": b.fx_a.dt.date().isoformat(),
        "a_price": float(b.fx_a.fx),
        "b_dt": b.fx_b.dt.date().isoformat(),
        "b_price": float(b.fx_b.fx),
        "dir": b.direction.value if hasattr(b.direction, "value") else str(b.direction),
    }


def _zs_state(z) -> dict:
    return {"sdt": z.sdt.date().isoformat(), "edt": z.edt.date().isoformat(), "zg": float(z.zg), "zd": float(z.zd)}


def run(symbol: str, start: date, step: int, warmup_days: int = 250) -> dict:
    since = date(start.year - 1, start.month, 1)
    g = load_index(symbol, since)
    if g.height < warmup_days + 30:
        raise SystemExit(f"数据不足: {g.height} 根")

    closes = [float(x) for x in g["close"]]
    lows = [float(x) for x in g["low"]]
    highs = [float(x) for x in g["high"]]
    dates = [x.date().isoformat() for x in g["dt"]]
    pdf = g.to_pandas()

    start_idx = next((i for i, d in enumerate(dates) if d >= start.isoformat()), None)
    if start_idx is None:
        raise SystemExit("起始日超出数据范围")

    # 全量最终结构（用于比对 confirmed 是否被后续改写）
    final = CZSC(fsk(pdf, freq=Freq.D))
    f_bi = {b.fx_a.dt.date().isoformat(): b for b in final.bi_list}
    f_zs = {z.sdt.date().isoformat(): z for z in final.zs_list}

    rows = []
    for i in range(start_idx, g.height, step):
        c = CZSC(fsk(pdf.iloc[: i + 1].copy(), freq=Freq.D))
        if not c.bi_list:
            continue
        close = closes[i]
        low60 = min(lows[max(0, i - 59) : i + 1])
        high60 = max(highs[max(0, i - 59) : i + 1])

        raw_bi = c.bi_list[-1]
        conf_bi = c.bi_list[-2] if len(c.bi_list) >= 2 else None
        raw_zs = c.zs_list[-1] if c.zs_list else None
        conf_zs = c.zs_list[-2] if len(c.zs_list) >= 2 else None

        # 分型（最新）
        fx_mark = None
        if c.fx_list:
            f = c.fx_list[-1]
            fx_mark = f.mark.value if hasattr(f.mark, "value") else str(f.mark)

        prev_close = closes[i - 1] if i >= 1 else None

        def _fwd(n: int) -> float | None:
            j = i + n
            return round(closes[j] / close - 1, 4) if j < len(closes) else None

        # ── 稳定性：confirmed 笔/中枢是否等于最终结构 ──
        conf_bi_stable = None
        if conf_bi is not None:
            fb = f_bi.get(conf_bi.fx_a.dt.date().isoformat())
            conf_bi_stable = bool(
                fb is not None and fb.fx_b.dt.date() == conf_bi.fx_b.dt.date() and abs(float(fb.fx_b.fx) - float(conf_bi.fx_b.fx)) < 1e-6
            )
        conf_zs_stable = None
        if conf_zs is not None:
            fz = f_zs.get(conf_zs.sdt.date().isoformat())
            conf_zs_stable = bool(
                fz is not None and abs(float(fz.zg) - float(conf_zs.zg)) < 1e-6 and abs(float(fz.zd) - float(conf_zs.zd)) < 1e-6
            )

        # ── raw 口径信号 ──
        raw_buy1 = bool(fx_mark == "底分型" and _bi_state(raw_bi)["dir"] == "向下")
        raw_bottom = bool(_bi_state(raw_bi)["dir"] == "向上" and _bi_state(raw_bi)["a_price"] <= low60 * 1.02)
        raw_break = bool(raw_zs is not None and prev_close is not None and close > raw_zs.zg and prev_close <= raw_zs.zg)

        # ── confirmed 口径信号 ──
        conf_buy1 = bool(
            conf_bi is not None
            and len(c.bi_list) >= 2
            and _bi_state(c.bi_list[-1])["dir"] == "向上"
            and _bi_state(conf_bi)["dir"] == "向下"
        )
        conf_bottom = bool(
            _bi_state(raw_bi)["dir"] == "向上" and _bi_state(raw_bi)["a_price"] <= low60 * 1.02
        )  # 向上笔起点已确认，与 raw 同口径
        conf_break = bool(conf_zs is not None and prev_close is not None and close > conf_zs.zg and prev_close <= conf_zs.zg)

        rows.append(
            {
                "date": dates[i],
                "close": close,
                "low60_gap": round(close / low60 - 1, 4),
                "high60_gap": round(close / high60 - 1, 4),
                "raw_buy1": raw_buy1,
                "conf_buy1": conf_buy1,
                "raw_break": raw_break,
                "conf_break": conf_break,
                "bottom_bi": conf_bottom,
                "conf_bi_stable": conf_bi_stable,
                "conf_zs_stable": conf_zs_stable,
                "ret5": _fwd(5),
                "ret10": _fwd(10),
                "ret20": _fwd(20),
                "ret60": _fwd(60),
            }
        )

    def _stats(key: str) -> dict:
        hits = [r for r in rows if r[key]]
        if not hits:
            return {"n": 0}
        res = {"n": len(hits)}
        for col in ("ret5", "ret10", "ret20", "ret60"):
            vals = [r[col] for r in hits if r[col] is not None]
            if vals:
                res[col] = {
                    "mean": round(sum(vals) / len(vals), 4),
                    "win": round(sum(1 for v in vals if v > 0) / len(vals), 3),
                    "min": min(vals),
                    "max": max(vals),
                }
        return res

    stab_bi = [r["conf_bi_stable"] for r in rows if r["conf_bi_stable"] is not None]
    stab_zs = [r["conf_zs_stable"] for r in rows if r["conf_zs_stable"] is not None]

    return {
        "symbol": symbol,
        "start": start.isoformat(),
        "step": step,
        "samples": len(rows),
        "stability": {
            "conf_bi": {"total": len(stab_bi), "stable": sum(1 for x in stab_bi if x), "move_rate": round(1 - sum(1 for x in stab_bi if x) / max(1, len(stab_bi)), 4)},
            "conf_zs": {"total": len(stab_zs), "stable": sum(1 for x in stab_zs if x), "move_rate": round(1 - sum(1 for x in stab_zs if x) / max(1, len(stab_zs)), 4)},
        },
        "signals": {
            "raw_buy1": _stats("raw_buy1"),
            "conf_buy1": _stats("conf_buy1"),
            "raw_break": _stats("raw_break"),
            "conf_break": _stats("conf_break"),
            "bottom_bi": _stats("bottom_bi"),
        },
        "rows": rows,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="000001.SH")
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--step", type=int, default=3)
    ap.add_argument("--out", default="/app/data/chan_confirm_bt.json")
    args = ap.parse_args()

    res = run(args.symbol, date.fromisoformat(args.start), args.step)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: res[k] for k in ("symbol", "start", "step", "samples", "stability", "signals")}, ensure_ascii=False, indent=1))
    print(f"\n明细已写入 {args.out}")
