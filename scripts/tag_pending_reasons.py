#!/usr/bin/env python3
"""给 ai_compute 链的待验标的打「待验原因」标签，顺带按当前判据重判一遍。

背景：2026-12 全量补齐后 A 股待验 214 条（59%），但「为什么待验」混在一起——
有的是 F10 主营没取到，有的是主营里有这块业务但占比不到 15%，
有的是主营前五项根本没有本环节专有词（主线其实是别的行业）。
打上标签后，公司池能直接看出哪几条值得追公告、哪几条可以放弃。

分类（与 judge_ai_compute_evidence.py 同一套 STRONG/BAN 词表）：
- no_disclosure：东财 F10 未返回主营构成（新股/次新/接口失败）
- low_share：命中本环节专有词，但占比 < 15%
- generic：前五项未命中本环节专有词，或命中的条目带别行业限定词
- moved：环节改归后尚未按新环节复核（本脚本会直接重判，一般不会残留）

用法：
  python3 scripts/tag_pending_reasons.py --dry     # 只统计，不写文件
  python3 scripts/tag_pending_reasons.py --apply   # 写回 ai_compute.json
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAIN_FILE = ROOT / "backend/app/configs/industry_chains/ai_compute.json"
MB_FILE = ROOT / "configs/industry_chains/ai_compute.main_business.json"

_spec = importlib.util.spec_from_file_location("judge", ROOT / "scripts/judge_ai_compute_evidence.py")
judge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(judge)  # type: ignore[union-attr]

REASON_TEXT = {
    "no_disclosure": "F10 主营暂缺",
    "low_share": "命中但占比<15%",
    "generic": "前五项无本环节业务",
    "data_error": "F10 占比异常",
    "dimension_missing": "F10 无产品拆分",
    "moved": "待按新环节复核",
}

# 主营命中但业务实质不是本环节的，明确不升级（人工复核结论）
EXCLUDE_SOLID = {
    "300693.SZ": "盛弘股份主业电能质量与储能 PCS，AI 供配电未单列",
    "002706.SZ": "良信股份低压电器通用件，非 AI 机房供配电模块",
}
TOP_N = judge.TOP_N
MIN_RATIO = judge.MIN_RATIO

# F10 常见「非产品维度」拆分：只按地区，或整家公司合并成一条，看不到产品结构
REGION_WORDS = (
    "中国内地", "中国大陆", "中国香港", "中国台湾", "境内", "境外", "国内", "国外",
    "华东", "华南", "华北", "华中", "西南", "西北", "东北", "亚洲", "欧洲", "北美",
    "外销", "内销", "其他地区", "海外",
)


def classify(rec: dict, data: dict | None) -> tuple[str, dict | None]:
    """返回 (原因, 可升真料的命中条目)。"""
    if not data or not data.get("items"):
        return "no_disclosure", None
    if any(it["ratio"] > 1.0 for it in data["items"][:TOP_N]):
        return "data_error", None
    top = data["items"][:TOP_N]
    if all(any(w in it["item"] for w in REGION_WORDS) for it in top):
        return "dimension_missing", None
    if len(top) == 1 and top[0]["ratio"] >= 0.95:
        return "dimension_missing", None
    words = [w.lower() for w in judge.STRONG.get(rec["node_id"], [])]
    top = data["items"][:TOP_N]
    best = None
    for it in top:
        text = it["item"].lower()
        if any(b in text for b in judge.BAN):
            continue
        if any(w in text for w in words):
            if it["ratio"] >= MIN_RATIO:
                return "moved", it
            if best is None or it["ratio"] > best["ratio"]:
                best = it
    if best is not None:
        return "low_share", None
    return "generic", None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    chain = json.loads(CHAIN_FILE.read_text(encoding="utf-8"))
    mb = json.loads(MB_FILE.read_text(encoding="utf-8"))["data"]

    tagged = collections.Counter()
    promoted = []
    touched = 0
    for rec in chain["companies"]:
        if rec.get("market") != "A" or rec.get("evidence") != "pending":
            continue
        reason, hit = classify(rec, mb.get(rec["symbol"]))
        if hit is not None and rec["symbol"] in EXCLUDE_SOLID:
            hit = None
            reason = "generic"
        if hit is not None:
            # 命中且占比够：按当前判据应为真料，直接升级
            rec["evidence"] = "solid"
            rec["report_date"] = (mb.get(rec["symbol"]) or {}).get("report_date")
            rec["evidence_ref"] = (
                f"东财F10·{rec['report_date'] or ''}主营：{judge.fmt((mb[rec['symbol']])['items'])}"
            )
            rec.pop("pending_reason", None)
            promoted.append((rec["symbol"], rec["name"], rec["node_id"], hit["item"], round(hit["ratio"] * 100, 1)))
            touched += 1
            continue
        # 让证据来源直接说清「为什么还停留在待验」，避免读者把「F10 没拆」当成「没这块业务」
        data = mb.get(rec["symbol"]) or {}
        rd = data.get("report_date") or ""
        items = data.get("items") or []
        if reason == "dimension_missing":
            rec["evidence_ref"] = (
                f"东财F10·{rd} 仅按「{items[0]['item']}」等非产品维度披露，看不到产品占比，需用年报补"
            )
        elif reason == "no_disclosure":
            rec["evidence_ref"] = "东财F10 暂未返回主营构成（次新/接口失败），需用招股书或年报补"
        elif reason == "data_error":
            rec["evidence_ref"] = f"东财F10·{rd} 占比合计超过 100%，数据异常，待核"
        rec["pending_reason"] = reason
        tagged[reason] += 1
        touched += 1

    print(f"待验重判：命中升级 {len(promoted)} 条，保留待验 {sum(tagged.values())} 条")
    for r, n in tagged.most_common():
        print(f"  {r:14s} {REASON_TEXT[r]:18s} {n}")
    for p in promoted:
        print("  ↑", *p)

    if args.apply and not args.dry:
        CHAIN_FILE.write_text(json.dumps(chain, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写回 {CHAIN_FILE}（改动 {touched} 条）")


if __name__ == "__main__":
    main()
