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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="/tmp/topbot.json")
    ap.add_argument("--out", default="frontend/src/pages/marketSignalBands.ts")
    args = ap.parse_args()

    data = json.load(open(args.src))
    out = [HEADER]
    for m in data["metrics"]:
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
    print("written", sum(1 for m in data["metrics"] if m.get("bands")), "series ->", args.out)


if __name__ == "__main__":
    main()
