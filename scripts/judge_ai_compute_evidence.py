#!/usr/bin/env python3
"""对 ai_compute 链指定标的做严格证据判定（主营占比口径），写回 ai_compute.json。

规则（比机器建议更严，三条同时满足才算 solid）：
1. 主营前 5 项里有条目命中该环节核心词；
2. 该条目占比 ≥ 15%；
3. 条目里不含别的行业限定词（音频/汽车/光伏/军工/医疗/电池/储能…），避免「射频芯片」「音频 SoC」被当算力芯片；
4. 机器建议不能是 concept（环节调整后 patch 可能没有该环节记录，此时按前三条判）。

用法：python3 scripts/judge_ai_compute_evidence.py --codes 300458.SZ 688018.SH ...
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "backend/app/configs/industry_chains"
CHAIN_FILE = CFG / "ai_compute.json"
MB_FILE = ROOT / "configs/industry_chains/ai_compute.main_business.json"
PATCH_FILE = ROOT / "configs/industry_chains/ai_compute.evidence.patch.json"
KW_FILE = ROOT / "configs/industry_chains/ai_compute.keywords.json"

BAN = [
    "音频", "蓝牙", "无线", "家电", "汽车", "光伏", "军工", "国防", "医疗", "医药",
    "游戏", "传媒", "教育", "金融", "零售", "照明", "安防", "手机", "可穿戴",
    "电池", "风电", "轨交", "船舶", "航空", "食品", "贸易", "地产", "物流",
    "新能源", "智能终端", "物联网", "wifi", "wi-fi", "触控", "机顶盒", "消费电子",
    "动力电池", "催化", "显示材料", "吸附", "建筑", "尾气", "空调", "家电",
    # 2026-12-19 复核新增：避免射频/工业激光/化工助剂被当成本环节业务
    "消费类电子", "激光器件", "光纤激光", "偶联剂", "橡胶", "塑料助剂",
]

# 环节专有强词：只有命中这些才算「本环节业务」，泛词（材料/芯片/设备/冷却）一律不算
STRONG: dict[str, list[str]] = {
    "up/chip": ["gpu", "asic", "cpu", "fpga", "npu", "加速卡", "智能计算", "算力芯片",
                "交换芯片", "以太网", "处理器芯片", "集成电路设计", "芯片设计", "晶圆代工", "代工"],
    "up/memory": ["存储", "内存", "dram", "nand", "hbm", "闪存", "固态硬盘", "lpddr", "ddr", "颗粒"],
    "up/package": ["封装", "封测", "载板", "bumping", "tsv", "2.5d", "chiplet", "凸块", "键合",
                   "探针卡", "探针台", "管壳", "wlcsp", "sip"],
    "up/equipment": ["刻蚀", "沉积", "炉管", "清洗设备", "cmp", "量测", "检测设备", "测试设备",
                     "测试机", "探针", "划片", "固晶", "离子注入", "光刻机", "涂胶显影", "eda",
                     "半导体设备", "专用设备", "石英", "真空", "晶体生长", "直写", "测试系统", "工艺装备"],
    "up/material": ["光刻胶", "特气", "电子气体", "湿电子化学品", "超纯水", "靶材", "硅片",
                    "碳化硅", "衬底", "塑封料", "底填胶", "硅微粉", "前驱体", "掩膜版", "光罩",
                    "磷化铟", "inp", "gaas", "电子级", "抛光液", "抛光垫", "氢氟酸", "硫酸",
                    "磷酸", "硅烷", "氪", "氩", "氦", "半导体材料", "锗", "镓", "铟", "电子化学品",
                    "塑封", "石英玻璃", "硅材料", "硅抛光片", "石英管", "石英砂"],
    "mid/optical": ["光模块", "光芯片", "光器件", "光纤", "光缆", "激光器", "硅光", "cpo",
                    "光引擎", "eml", "vcsel", "光通信", "tia", "driver", "光收发"],
    "mid/copper": ["连接器", "铜缆", "高速铜", "线缆", "aec", "dac", "pcie", "背板"],
    "mid/pcb": ["pcb", "印制电路板", "ccl", "覆铜板", "铜箔", "电子布", "玻纤布", "电子纱", "mlcc",
                "载带", "被动元件", "电容", "电感", "磁材", "pcb光刻胶"],
    "mid/power": ["电源", "bbu", "ups", "hvdc", "母线", "pdu", "柴发", "变压器", "配电", "备电"],
    "mid/cooling": ["液冷", "冷板", "cdu", "冷却塔", "散热", "氟化液", "浸没", "快接", "热管理"],
    "down/server": ["服务器", "整机", "odm", "交换机", "整机柜"],
    "down/idc": ["idc", "数据中心", "算力", "云计算", "机柜租赁", "运维"],
}
MIN_RATIO = 0.15
TOP_N = 5


def fmt(items: list[dict]) -> str:
    return " / ".join(f"{i['item']}{i['ratio'] * 100:.1f}%" for i in items[:3])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", nargs="+", required=True)
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    chain = json.loads(CHAIN_FILE.read_text(encoding="utf-8"))
    mb = json.loads(MB_FILE.read_text(encoding="utf-8"))["data"]
    patch = json.loads(PATCH_FILE.read_text(encoding="utf-8"))
    kw = json.loads(KW_FILE.read_text(encoding="utf-8"))

    by_sym = {c["symbol"]: c for c in chain["companies"]}
    solid, pending, missing = [], [], []

    for sym in args.codes:
        rec = by_sym.get(sym)
        if not rec:
            missing.append((sym, "不在链里"))
            continue
        data = mb.get(sym)
        if not data or not data.get("items"):
            pending.append((sym, rec["name"], "无 F10 主营数据"))
            rec["evidence"] = "pending"
            rec["evidence_ref"] = "参考站·环节归属，F10 主营暂缺，占比待补"
            continue
        node = rec["node_id"]
        words = [w.lower() for w in STRONG.get(node, [])]
        top = data["items"][:TOP_N]
        hit = None
        for it in top:
            text = it["item"].lower()
            if any(b in text for b in BAN):
                continue
            if any(w in text for w in words) and it["ratio"] >= MIN_RATIO:
                hit = it
                break
        sug = (patch.get(sym) or {}).get(node, {}).get("suggested_evidence", "")
        rd = data.get("report_date") or ""
        if hit and sug in ("solid", ""):
            rec["evidence"] = "solid"
            rec["evidence_ref"] = f"东财F10·{rd}主营：{fmt(data['items'])}"
            rec["report_date"] = rd
            solid.append((sym, rec["name"], node, hit["item"], hit["ratio"]))
        else:
            rec["evidence"] = "pending"
            reason = "" if hit else "前五项未命中本环节核心词或占比不足"
            rec["evidence_ref"] = f"东财F10·{rd}主营以{data['items'][0]['item']}为主，本环节占比待补" + (f"（{reason}）" if reason else "")
            rec["report_date"] = rd
            pending.append((sym, rec["name"], rec["evidence_ref"]))

    print(f"solid {len(solid)} | pending {len(pending)} | missing {len(missing)}")
    for s in solid:
        print("  ✔", *s)
    for p in pending:
        print("  ·", p[0], p[1], "|", p[2])
    for m in missing:
        print("  ✘", *m)

    if not args.dry:
        CHAIN_FILE.write_text(json.dumps(chain, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("已写回 ai_compute.json")


if __name__ == "__main__":
    main()
