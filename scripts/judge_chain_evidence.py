#!/usr/bin/env python3
"""通用证据判定：按 `<chain>.keywords.json` 判 solid / pending，并给待验打原因。

规则与 ai_compute 一致：
1. 主营前 5 项里有条目命中该环节专有词；
2. 该条目占比 ≥ 15%；
3. 条目不含别行业限定词（BAN）；
4. 占比合计不得 > 100%（数据异常）、不得只按地区/单品类披露（维度缺失）。

用法：
  python3 scripts/judge_chain_evidence.py --chain power [--dry]
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAIN_DIR = ROOT / "backend/app/configs/industry_chains"
KW_DIR = ROOT / "configs/industry_chains"

TOP_N = 5
MIN_RATIO = 0.15

BAN = [
    "音频", "蓝牙", "家电", "汽车", "光伏组件", "军工", "国防", "医疗", "医药", "游戏",
    "传媒", "教育", "金融", "零售", "照明", "安防", "手机", "可穿戴", "电池回收",
    "风电整机", "轨道交通", "船舶", "航空运输", "食品", "贸易", "地产", "物流",
    "消费电子", "物联网", "wifi", "wi-fi", "触控", "催化", "显示材料", "建筑",
    "尾气", "空调", "橡胶", "塑料助剂", "纺织", "养殖",
]

REGION_WORDS = (
    "中国内地", "中国大陆", "中国香港", "中国台湾", "境内", "境外", "国内", "国外",
    "华东", "华南", "华北", "华中", "西南", "西北", "东北", "亚洲", "欧洲", "北美",
    "外销", "内销", "其他地区", "海外", "分部间",
)

REASON_TEXT = {
    "no_disclosure": "F10 主营暂缺",
    "low_share": "命中但占比<15%",
    "generic": "前五项无本环节专有业务",
    "dimension_missing": "F10 无产品拆分",
    "data_error": "F10 占比异常",
}


def fmt(items: list[dict], n: int = 3) -> str:
    return " / ".join(f"{i['item']}{i['ratio'] * 100:.1f}%" for i in items[:n])


def classify(node_id: str, data: dict | None, keywords: dict[str, list[str]]) -> tuple[str, dict | None]:
    if not data or not data.get("items"):
        return "no_disclosure", None
    top = data["items"][:TOP_N]
    if any(it["ratio"] > 1.0 for it in top):
        return "data_error", None
    if all(any(w in it["item"] for w in REGION_WORDS) for it in top):
        return "dimension_missing", None

    ban = keywords.get("_ban") or BAN
    words = [w.lower() for w in keywords.get(node_id, [])]
    best = None
    for it in top:
        text = it["item"].lower()
        if any(b in text for b in ban):
            continue
        if any(w in text for w in words):
            if it["ratio"] >= MIN_RATIO:
                return "solid", it
            if best is None or it["ratio"] > best["ratio"]:
                best = it
    if best is None and len(top) <= 2 and top[0]["ratio"] >= 0.7:
        # 只给一两条合并品类名（「电气设备产品」「新能源产品」「工程业务」这种），
        # 说明披露粒度停在事业部层，看不到产品占比——是「看不见」，不是「没有」。
        return "dimension_missing", None
    return ("low_share" if best is not None else "generic"), None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chain", required=True)
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    chain_file = CHAIN_DIR / f"{args.chain}.json"
    mb_file = KW_DIR / f"{args.chain}.main_business.json"
    kw_file = KW_DIR / f"{args.chain}.keywords.json"

    chain = json.loads(chain_file.read_text(encoding="utf-8"))
    mb = json.loads(mb_file.read_text(encoding="utf-8"))["data"]
    keywords = json.loads(kw_file.read_text(encoding="utf-8"))

    tagged = collections.Counter()
    solid, pending = [], []
    for rec in chain["companies"]:
        if rec.get("market") != "A":
            continue
        data = mb.get(rec["symbol"])
        reason, hit = classify(rec["node_id"], data, keywords)
        rd = (data or {}).get("report_date") or ""
        items = (data or {}).get("items") or []
        if hit is not None:
            rec["evidence"] = "solid"
            rec["report_date"] = rd
            rec["evidence_ref"] = f"东财F10·{rd}主营：{fmt(items)}"
            rec.pop("pending_reason", None)
            solid.append((rec["symbol"], rec["name"], rec["node_id"], hit["item"], round(hit["ratio"] * 100, 1)))
        else:
            rec["evidence"] = "pending"
            rec["pending_reason"] = reason
            rec["report_date"] = rd
            if reason == "dimension_missing":
                rec["evidence_ref"] = f"东财F10·{rd} 仅按「{items[0]['item']}」等非产品维度披露，看不到产品占比，需用年报补"
            elif reason == "no_disclosure":
                rec["evidence_ref"] = "东财F10 暂未返回主营构成，需用招股书或年报补"
            elif reason == "data_error":
                rec["evidence_ref"] = f"东财F10·{rd} 占比合计超过 100%，数据异常，待核"
            else:
                first = items[0]["item"] if items else "—"
                rec["evidence_ref"] = f"东财F10·{rd}主营以{first}为主，本环节占比待补"
            pending.append((rec["symbol"], rec["name"], reason))

    print(f"solid {len(solid)} | pending {len(pending)}")
    for r, n in tagged.most_common():
        pass
    print("待验原因：", dict(collections.Counter(p[2] for p in pending)))
    for s in solid:
        print("  ✔", *s)
    for p in pending:
        print("  ·", p[0], p[1], REASON_TEXT[p[2]])

    if not args.dry:
        chain_file.write_text(json.dumps(chain, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写回 {chain_file}")


if __name__ == "__main__":
    main()
