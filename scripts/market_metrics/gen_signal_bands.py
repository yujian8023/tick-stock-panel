#!/usr/bin/env python3
"""把 topbot_export.py 的 JSON 转成前端分档常量 marketSignalBands.ts。

用法：
    docker exec tsp /app/.venv/bin/python /tmp/tbexp.py > /tmp/topbot.json
    python3 scripts/market_metrics/gen_signal_bands.py --src /tmp/topbot.json \
        --out frontend/src/pages/marketSignalBands.ts
"""
import argparse
import json

HEADER = """// 自动生成：scripts/market_metrics/topbot_export.py + gen_signal_bands.py
// 口径：ZigZag 30% 的 5 顶 5 底；顶/底概率 = 该档 ±30 日内出现真转折的交易日占比；
// fwd = 该档买入持有一年的上证收益均值（%）；topCnt/botCnt = 该档覆盖的真顶/真底个数。
// 不要手改，改口径请重跑脚本。
export type SignalBand = {
  label: string
  n: number
  top: number
  bot: number
  fwd: number | null
  topCnt: number
  botCnt: number
}

export const SIGNAL_BANDS: Record<string, SignalBand[]> = {
"""


TRIGGER_HEAD = """// 自动生成：scripts/market_metrics/gen_signal_bands.py
// 每侧收录所有达到判定门槛（≥1.8× 基线）的档位；读数落在任一带内即可算击中。
export type SignalTrigger = {
  /** 缺省=5年分位；填写则用该 variants 的最新原始值判档（如 amount_ratio250） */
  source?: string
  bands: [number, number][]
  best: number
  mult: number
  cnt: number
}
export type SignalSides = { top?: SignalTrigger; bot?: SignalTrigger }

export const SIGNAL_TRIGGERS: Record<string, SignalSides> = {
"""

# 分位之外的分项触发（如全A成交额的年量能判底），export JSON 没有这些档，
# 但重跑本脚本时不能丢，统一在这里合并。
EXTRA_TRIGGERS: dict[str, dict[str, dict]] = {
    "amount_yi": {
        "bot": {
            "source": "amount_ratio250",
            "bands": [[0, 0.6]],
            "best": 23.6,
            "mult": 4.12,
            "cnt": 4,
        },
    },
}

MULT = 1.8
TH = 6 * MULT

# 2026-12-13 起从市场指标页移除的指标：不导出分档与触发，避免重跑生成器又把它们带回来。
HIDDEN_KEYS = {
    "score",
    "limit_up",
    "limit_down",
    "max_consecutive",
    "vol20",
    "amount_ma20_ratio",
    "etf_ratio20",
}

# 与 marketSignalNotes.ts 的判定一致：只有判出的方向才纳入统计，
# 否则「判不出」的指标会因为某一档偶然超过门槛而被误算成能判顶/底。
VERDICT_SIDES = {
    "双向可辨": ("top", "bot"),
    "仅能判顶": ("top",),
    "仅能判底": ("bot",),
}


def write_triggers(data, out: str) -> int:
    rows = []
    for m in data["metrics"]:
        if m["key"] in HIDDEN_KEYS:
            continue
        allowed = VERDICT_SIDES.get(m.get("verdict"), ())
        sides = []
        for side, field, bands in (
            ("top", "bestTop", m.get("bands")),
            ("bot", "bestBot", m.get("bands")),
        ):
            if side not in allowed or not bands:
                continue
            hit_bands = [b for b in bands if b[side] >= TH]
            if not hit_bands:
                continue
            spans = ", ".join(
                "[%d, %d]" % (int(b["lo"]), int(b["hi"])) for b in hit_bands
            )
            best = m.get(field)
            sides.append(
                "%s: { bands: [%s], best: %s, mult: %s, cnt: %d }"
                % (
                    side,
                    spans,
                    max(b[side] for b in hit_bands),
                    best["mult"] if best else 0,
                    best["cnt"] if best else 0,
                )
            )
        # 合并分项触发（分位表里没有，但判定需要保留；不受 export verdict 限制）
        for side, cfg in EXTRA_TRIGGERS.get(m["key"], {}).items():
            if any(s.startswith(f"{side}:") for s in sides):
                continue
            spans = ", ".join("[%s, %s]" % (b[0], b[1]) for b in cfg["bands"])
            sides.append(
                "%s: { source: '%s', bands: [%s], best: %s, mult: %s, cnt: %d }"
                % (
                    side,
                    cfg["source"],
                    spans,
                    cfg["best"],
                    cfg["mult"],
                    cfg["cnt"],
                )
            )
        if sides:
            rows.append("  %s: { %s }," % (m["key"], ", ".join(sides)))
    with open(out, "w") as f:
        f.write(TRIGGER_HEAD + "\n".join(rows) + "\n}\n")
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="/tmp/topbot.json")
    ap.add_argument("--out", default="frontend/src/pages/marketSignalBands.ts")
    ap.add_argument("--triggers", default="frontend/src/pages/marketSignalTriggers.ts")
    args = ap.parse_args()

    data = json.load(open(args.src))
    out = [HEADER]
    for m in data["metrics"]:
        if m["key"] in HIDDEN_KEYS:
            continue
        bands = m.get("bands")
        if not bands:
            continue
        out.append(f"  {m['key']}: [\n")
        for b in bands:
            fwd = "null" if b["fwd"] is None else b["fwd"]
            out.append(
                "    { label: '%s', n: %d, top: %s, bot: %s, fwd: %s, topCnt: %d, botCnt: %d },\n"
                % (b["label"], b["n"], b["top"], b["bot"], fwd, b["topCnt"], b["botCnt"])
            )
        out.append("  ],\n")
    out.append("}\n")

    with open(args.out, "w") as f:
        f.write("".join(out))
    print("written", sum(1 for m in data["metrics"] if m.get("bands") and m["key"] not in HIDDEN_KEYS), "series ->", args.out)
    print("triggers:", write_triggers(data, args.triggers), "indicators ->", args.triggers)


if __name__ == "__main__":
    main()
