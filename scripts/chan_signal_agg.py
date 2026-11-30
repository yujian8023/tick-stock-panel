"""汇总 chan_signal_tighten_test.py 的批量结果（全市场抽样复测用）。

对同一批标的、多个信号口径做两级聚合：
- 信号加权：把每个信号当成一笔交易，按信号数加权（大样本标的权重大）
- 标的等权：先算每只标的的指标，再对标的取均值与中位数（每只票一票）

用法（容器内）：
    docker exec -w /app tsp /app/.venv/bin/python /app/data/chan_signal_agg.py \
        --glob '/app/data/samp_*.json' --out /app/data/samp_summary.json
"""

from __future__ import annotations

import argparse
import glob
import json
import statistics

# (键, 展示名, 分组) —— 分组用于同一信号的旧/新口径对比
SIGNALS = [
    ("buy1_v1", "1买 旧", "buy1"),
    ("buy1_v4", "1买 新", "buy1"),
    ("bottom_v1", "底笔 旧", "bottom"),
    ("bottom_v3", "底笔 新", "bottom"),
    ("break_v1", "突破 旧", "break"),
    ("break_v2", "突破 新", "break"),
]
METRICS = ["n", "cover", "hit", "precise", "ret20", "win20"]


def wavg(vals: list[tuple[float, float]]) -> float | None:
    """按权重加权平均，忽略权重为 0 的项。"""
    tot = sum(w for _, w in vals)
    if tot <= 0:
        return None
    return round(sum(v * w for v, w in vals) / tot, 4)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--glob", default="/app/data/samp_*.json")
    ap.add_argument("--out", default="")
    ap.add_argument("--min-samples", type=int, default=60, help="采样数低于此值的标的丢弃")
    args = ap.parse_args()

    files = sorted(glob.glob(args.glob))
    rows, skipped = [], 0
    for f in files:
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            skipped += 1
            continue
        if d.get("samples", 0) < args.min_samples:
            skipped += 1
            continue
        rows.append(d)

    result = {"files": len(files), "used": len(rows), "skipped": skipped,
              "samples_total": sum(r["samples"] for r in rows), "signals": {}}

    print(f"标的: 命中 {len(rows)} / 文件 {len(files)}（跳过 {skipped}，阈值 samples>={args.min_samples}）")

    for key, label, group in SIGNALS:
        vals = [r["signals"].get(key) or {} for r in rows]
        n_total = sum(v.get("n", 0) for v in vals)
        entry = {"n_total": n_total, "stocks_with_signal": sum(1 for v in vals if v.get("n", 0) > 0)}

        # 信号加权
        for m in ["cover", "hit", "precise", "ret20", "win20"]:
            entry[f"w_{m}"] = wavg([(v[m], v["n"]) for v in vals if v.get("n", 0) > 0 and v.get(m) is not None])

        # 标的等权（只统计有信号的标的）
        for m in ["hit", "ret20", "win20"]:
            arr = [v[m] for v in vals if v.get("n", 0) > 0 and v.get(m) is not None]
            entry[f"s_{m}"] = {
                "mean": round(sum(arr) / len(arr), 4) if arr else None,
                "median": round(statistics.median(arr), 4) if arr else None,
                "stocks": len(arr),
            }
        result["signals"][key] = {"label": label, "group": group, **entry}

        print(f"\n{label} ({key}): n={n_total} 有信号标的={entry['stocks_with_signal']}")
        print("  加权: hit=%(w_hit)s ret20=%(w_ret20)s win20=%(w_win20)s" % entry)
        if entry["s_ret20"]["stocks"]:
            print("  等权: ret20 均值=%(mean)s 中位=%(median)s（%(stocks)s 只）" % entry["s_ret20"])

    # 同一分组内新旧口径逐标的胜负
    print("\n逐标的对比（同一标的、有信号的才计入）:")
    seen_groups: set[str] = set()
    for _, _, group in SIGNALS:
        if group in seen_groups:
            continue
        seen_groups.add(group)
        keys = [k for k, _, g in SIGNALS if g == group]
        if len(keys) != 2:
            continue
        old, new = keys
        better = worse = zero = 0
        for r in rows:
            o, nw = r["signals"].get(old) or {}, r["signals"].get(new) or {}
            if not o.get("n") or not nw.get("n") or o.get("ret20") is None or nw.get("ret20") is None:
                continue
            if nw["ret20"] > o["ret20"] + 1e-9:
                better += 1
            elif nw["ret20"] < o["ret20"] - 1e-9:
                worse += 1
            else:
                zero += 1
        print(f"  {group}: 新优于旧 {better} / 旧优于新 {worse} / 持平 {zero}")
        result.setdefault("pairwise", {})[group] = {"better": better, "worse": worse, "equal": zero}

    # 1买覆盖率：有信号标的占比（信号太稀疏会让筛选页几乎不出结果）
    for key, label, _ in SIGNALS:
        vals = [r["signals"].get(key) or {} for r in rows]
        cover_ratio = round(sum(1 for v in vals if v.get("n", 0) > 0) / len(rows), 3) if rows else None
        result["signals"][key]["stocks_ratio"] = cover_ratio
    print("\n有信号标的占比:")
    for key, label, _ in SIGNALS:
        print(f"  {label}: {result['signals'][key]['stocks_ratio']}")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=1)
        print(f"\n已写入 {args.out}")


if __name__ == "__main__":
    main()
