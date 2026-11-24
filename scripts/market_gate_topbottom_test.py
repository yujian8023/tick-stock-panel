"""市场环境闸门的顶底识别力检验（上证 000001.SH）。

背景：想给「磨底小盘」组合加一道环境闸门（防守/进攻）。按既定规则，新指标必须先
证明能判上证顶底，才允许纳入顶底命中统计。本脚本就是这道门槛的检验。

检验方法：
  1. 用 5% 阈值的 zigzag 识别上证摆动顶/底（收盘价），剔除起点与未确认的尾点。
  2. 对每个候选信号，计算：
     - 覆盖率：信号日占比（越高越像"一直空仓"）
     - 命中率：顶（底）前后 ±K 个交易日内是否出现过信号
     - 精度：信号日中 ±5 日内有顶（底）的比例
     - 信号后 20 日上证均值收益 / 20 日内最大回撤
     - 择时净值：信号日收盘确认、**次日**空仓，与买入持有对比
  3. 随机对照：随机空仓同样天数 3000 次，看真实择时净值在随机分布中的分位。

关键教训（脚本里用注释标出）：择时仓位必须落在 t+1。若写成"信号日当天空仓"，
用的是当天收盘才知的信息，属于未来函数，会凭空造出 +50% 以上的假收益。

用法：
  docker cp scripts/market_gate_topbottom_test.py tsp:/tmp/g.py
  docker exec -w /app tsp /app/.venv/bin/python /tmp/g.py            # 上证自身指标
  docker exec -w /app tsp /app/.venv/bin/python /tmp/g.py --with-market   # 加阶段结构/宽度
"""
from __future__ import annotations

import argparse
import glob
import sys

import numpy as np
import polars as pl

MARKET = False


def load_index(start: str = "2024-07-20") -> tuple[list[str], np.ndarray]:
    files = [
        f
        for f in sorted(glob.glob("/app/data/kline_index_daily/date=*/part.parquet"))
        if f.split("date=")[1][:10] >= start
    ]
    ix = (
        pl.concat([pl.read_parquet(f) for f in files])
        .filter(pl.col("symbol") == "000001.SH")
        .sort("date")
        .select(["date", "close"])
    )
    ix = ix.with_columns(pl.col("date").cast(pl.Utf8).str.slice(0, 10).alias("ds"))
    ds = ix["ds"].to_list()
    p = ix["close"].to_numpy().astype(float)
    return ds, p


def zigzag(p: np.ndarray, th: float = 0.05) -> list[tuple[str, int, float]]:
    """带确认的摆动点：价格反向走 th 才确认前一个极值。"""
    hi = lo = p[0]
    hi_i = lo_i = 0
    direction = 0
    piv: list[tuple[str, int, float]] = []
    for i, x in enumerate(p):
        if direction >= 0 and x > hi:
            hi, hi_i = x, i
        if direction <= 0 and x < lo:
            lo, lo_i = x, i
        if direction == 0:
            if x <= hi * (1 - th):
                piv.append(("H", hi_i, hi))
                direction, lo, lo_i = -1, x, i
            elif x >= lo * (1 + th):
                piv.append(("L", lo_i, lo))
                direction, hi, hi_i = 1, x, i
        elif direction == 1:
            if x <= hi * (1 - th):
                piv.append(("H", hi_i, hi))
                direction, lo, lo_i = -1, x, i
        else:
            if x >= lo * (1 + th):
                piv.append(("L", lo_i, lo))
                direction, hi, hi_i = 1, x, i
    return piv


def moving_avg(p: np.ndarray, w: int) -> np.ndarray:
    out = np.full(len(p), np.nan)
    if len(p) < w:
        return out
    cs = np.cumsum(p)
    out[w - 1 :] = (cs[w - 1 :] - np.concatenate([[0], cs[:-w]])) / w
    return out


def evaluate(name: str, sig: np.ndarray, targets: list[int], p: np.ndarray, fwd20: np.ndarray, dd20: np.ndarray) -> None:
    sig = np.nan_to_num(sig.astype(float)).astype(bool)
    cov = sig.mean() * 100
    hits = []
    for k in (3, 5, 10):
        hits.append(
            sum(1 for t in targets if sig[max(0, t - k) : t + k + 1].any()) / len(targets) * 100
            if targets
            else np.nan
        )
    f = fwd20[sig & ~np.isnan(fwd20)]
    d = dd20[sig & ~np.isnan(dd20)]
    prec = 0
    for t in np.where(sig)[0]:
        if any(abs(t - x) <= 5 for x in targets):
            prec += 1
    prec = prec / max(1, sig.sum()) * 100
    print(
        "%-26s 覆盖%5.1f%% K3%5.1f%% K5%5.1f%% K10%5.1f%% 精度%5.1f%% 后20日%+6.2f%% 后20日回撤%+6.2f%%"
        % (name, cov, hits[0], hits[1], hits[2], prec, np.mean(f) * 100 if len(f) else 0,
           np.mean(d) * 100 if len(d) else 0)
    )


def index_tests(ds: list[str], p: np.ndarray) -> None:
    n = len(p)
    piv = zigzag(p)
    tops = [i for k, i, _ in piv if k == "H"][1:]  # 去掉起点
    bots = [i for k, i, _ in piv if k == "L"]
    print("上证 %s ~ %s  %d 日；摆动顶 %d / 底 %d" % (ds[0], ds[-1], n, len(tops), len(bots)))
    for k, i, _ in piv:
        print("   %s %s %.1f" % (k, ds[i], p[i]))

    m20, m60 = moving_avg(p, 20), moving_avg(p, 60)
    mom20 = np.full(n, np.nan)
    mom20[20:] = p[20:] / p[:-20] - 1
    dd250 = np.full(n, np.nan)
    for i in range(250, n):
        dd250[i] = p[i] / p[i - 250 : i + 1].max() - 1
    fwd20 = np.full(n, np.nan)
    fwd20[:-20] = p[20:] / p[:-20] - 1
    dd20 = np.full(n, np.nan)
    for i in range(n - 20):
        dd20[i] = p[i : i + 21].min() / p[i] - 1

    print("\n完美择时上限：顶后20日 %+.2f%% / 底后20日 %+.2f%% / 全样本 %+.2f%%"
          % (np.mean([p[t + 20] / p[t] - 1 for t in tops if t + 20 < n]) * 100,
             np.mean([p[t + 20] / p[t] - 1 for t in bots if t + 20 < n]) * 100,
             np.nanmean(fwd20) * 100))

    print("\n--- 防守信号 vs 顶部 ---")
    for name, sig in [
        ("close < ma20", p < m20),
        ("close < ma60", p < m60),
        ("ma20 < ma60", m20 < m60),
        ("mom20 < 0", mom20 < 0),
        ("dd250 < -5%", dd250 < -0.05),
        ("dd250 < -8%", dd250 < -0.08),
    ]:
        evaluate(name, sig, tops, p, fwd20, dd20)

    print("\n--- 进攻信号 vs 底部 ---")
    for name, sig in [
        ("close>ma20 & ma20>ma60", (p > m20) & (m20 > m60)),
        ("mom20 > 0", mom20 > 0),
    ]:
        evaluate(name, sig, bots, p, fwd20, dd20)


def market_tests(ds: list[str], p: np.ndarray) -> None:
    """阶段结构 + 市场宽度。面板需要 pos250 预热，有效区间约 311 日。"""
    sys.path.insert(0, "/app")
    from app.services.cycle_stage import add_features, attach_meta, load_panel, score_stages

    df = load_panel(None, tail_files=560)
    df = score_stages(attach_meta(add_features(df))).select(
        ["symbol", "date", "stage", "close"]
    ).sort(["symbol", "date"])
    df = df.with_columns(pl.col("close").shift(1).over("symbol").alias("pc"))
    day = (
        df.filter(pl.col("stage").is_not_null() & pl.col("pc").is_not_null())
        .group_by("date")
        .agg([
            (pl.col("stage") == 5).mean().alias("r5"),
            (pl.col("stage") == 6).mean().alias("r6"),
            (pl.col("stage") == 4).mean().alias("r4"),
            (pl.col("close") > pl.col("pc")).mean().alias("up"),
        ])
        .sort("date")
    )
    day = day.with_columns(pl.col("date").dt.strftime("%Y-%m-%d").alias("ds"))
    day = day.filter(pl.col("ds") >= pl.lit("2025-08-12"))
    mdates = day["ds"].to_list()
    r5, r6, up = day["r5"].to_numpy(), day["r6"].to_numpy(), day["up"].to_numpy()

    # 对齐上证
    ixd = dict(zip(ds, p))
    mp = np.array([ixd.get(x, np.nan) for x in mdates], float)
    n = len(mp)
    fwd20 = np.full(n, np.nan)
    fwd20[:-20] = mp[20:] / mp[:-20] - 1
    dd20 = np.full(n, np.nan)
    for i in range(n - 20):
        dd20[i] = mp[i : i + 21].min() / mp[i] - 1

    piv = zigzag(mp[~np.isnan(mp)])
    tops = [i for k, i, _ in piv if k == "H"][1:]
    bots = [i for k, i, _ in piv if k == "L"]
    print("\n阶段可用区间 %s ~ %s（%d 日）；区间内顶 %d / 底 %d"
          % (mdates[0], mdates[-1], n, len(tops), len(bots)))
    q = lambda v, pct: np.nanpercentile(v, pct)

    print("\n--- 防守（按分位阈值）---")
    for name, sig in [
        ("退潮占比 > p90", r5 > q(r5, 90)),
        ("退潮占比 > p75", r5 > q(r5, 75)),
        ("上涨家数 < p10", up < q(up, 10)),
        ("上涨家数 < p25", up < q(up, 25)),
    ]:
        evaluate(name, sig, tops, mp, fwd20, dd20)

    print("\n--- 进攻 ---")
    for name, sig in [
        ("磨底占比 > p90", r6 > q(r6, 90)),
        ("磨底占比 > p75", r6 > q(r6, 75)),
        ("上涨家数 > p90", up > q(up, 90)),
    ]:
        evaluate(name, sig, bots, mp, fwd20, dd20)

    # 择时净值：正确做法是 t 日收盘确认、t+1 空仓
    ret = np.zeros(n)
    ret[1:] = mp[1:] / mp[:-1] - 1

    def timing(label: str, sig: np.ndarray) -> None:
        pos = np.ones(n)
        for i in np.where(sig)[0]:
            if i + 1 < n:
                pos[i + 1] = 0  # 次日空仓，无未来函数
        nav = np.cumprod(1 + ret * pos)
        bh = np.cumprod(1 + ret)
        ddn = (nav / np.maximum.accumulate(nav) - 1).min()
        ddb = (bh / np.maximum.accumulate(bh) - 1).min()
        print("%-22s 择时 %+7.1f%% 回撤%6.1f%% | 买入持有 %+7.1f%% 回撤%6.1f%% | 空仓日 %4.1f%%"
              % (label, (nav[-1] - 1) * 100, ddn * 100, (bh[-1] - 1) * 100, ddb * 100,
                 (1 - pos[1:].mean()) * 100))

        # 随机对照
        rng = np.random.default_rng(42)
        cnt = int(sig.sum())
        out = []
        for _ in range(2000):
            p3 = np.ones(n)
            for j in rng.choice(np.arange(1, n), size=cnt, replace=False):
                p3[j] = 0
            out.append(np.cumprod(1 + ret * p3)[-1])
        out = np.array(out)
        print("   随机空仓同天数: 中位%+.1f%% p95%+.1f%% | 真实分位 %.1f%%"
              % ((np.median(out) - 1) * 100, (np.percentile(out, 95) - 1) * 100,
                 (out < nav[-1]).mean() * 100))

    print("\n--- 择时净值（t 收盘确认、t+1 空仓）---")
    timing("退潮占比 > p90", r5 > q(r5, 90))
    timing("上涨家数 < p10", up < q(up, 10))
    timing("退潮>p90 或 宽度<p10", (r5 > q(r5, 90)) | (up < q(up, 10)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-market", action="store_true", help="加测阶段结构/市场宽度")
    ap.add_argument("--start", default="2024-07-20")
    args = ap.parse_args()

    ds, p = load_index(args.start)
    index_tests(ds, p)
    if args.with_market:
        market_tests(ds, p)


if __name__ == "__main__":
    main()
