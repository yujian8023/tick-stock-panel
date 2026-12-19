#!/usr/bin/env python3
"""把参考站（ainiusq）里属于 AI 算力/AI 基建的 A 股标的与本地 ai_compute.json 比对，输出待补清单。

用法：
  python3 scripts/sync_ai_compute_from_reference.py                 # 只打印差异与映射结果
  python3 scripts/sync_ai_compute_from_reference.py --json out.json # 落盘待补清单（供后续 apply）
  python3 scripts/sync_ai_compute_from_reference.py --apply         # 直接写入 ai_compute.json（evidence=pending）

设计口径：
- 只收 A 股（6 位代码，排除「A股·待上市」）；
- 参考站 chain 里属于 AI 算力/AI 基建/存储链/封装链的都算候选；
- 电力运营、核电、铀、天然气、燃气轮机、电网侧设备、土建 EPC、金属冶炼、AI 眼镜/手机、智驾、
  医疗、机器人等不属于 AI 算力 12 环节，一律排除（这些归「全球电力」等其它链）。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAIN_FILE = ROOT / "backend/app/configs/industry_chains/ai_compute.json"
REF_FILE = ROOT.parent / "reference/ainiusq/ai_levels_feed.js"

CHAIN_KEYWORDS = [
    "AI算力", "AI基建", "英伟达链", "昇腾链", "海力士", "三星链",
    "长江存储链", "长鑫存储链", "康宁玻璃基板", "AI核电", "先进封装/HBM",
    "科技扩库",
]

# 排除项：语义上不属于 AI 算力 12 环节（归「全球电力」「资源材料」「具身」等链）
EXCLUDE = [
    "核电", "核级", "核电站", "SMR", "铀", "天然气", "气源", "燃气轮机", "气电",
    "IPP", "电网", "输变电", "特高压", "一次设备", "二次设备", "高压开关",
    "土建", "EPC", "洁净室", "机电总包",
    "铜·冶炼", "铜冶炼", "铜金", "钼", "锡·", "铝·", "稀土", "铅锌", "铟锌",
    "锗原料", "工业硅", "有机硅", "矿业",
    "AI眼镜", "XR", "AI手机", "智驾", "激光雷达", "Robotaxi", "DRIVE",
    "医疗", "AI制药", "机器人", "加密", "ETF", "指数", "壳资源", "借壳",
    "量子计算", "端侧整机", "车载触显", "蜂窝模组", "金融",
]

# segment -> 环节（按顺序匹配，先特殊后一般）
RULES: list[tuple[list[str], str]] = [
    # 材料优先（避免被「光刻」「封装」等设备词抢走）
    (["光刻胶", "药水", "电镀液", "焊料", "助焊剂", "硅微粉", "塑封料", "底填胶", "超纯水", "UPW", "掩膜版", "光罩", "湿电子化学品"], "up/material"),
    # 封装段设备
    (["CMP / 电镀", "CMP/电镀", "封装设备", "减薄", "划片"], "up/equipment"),
    # 连接
    (["高速连接器", "铜缆", "铜合金", "PCIe", "布线", "连接器", "AEC", "DAC"], "mid/copper"),
    # 光
    (["光模块", "光芯片", "光器件", "激光器", "光纤", "光缆", "CPO", "硅光", "DCI", "TIA", "Driver", "EML", "VCSEL", "外延片"], "mid/optical"),
    # 液冷散热
    (["液冷", "冷板", "CDU", "快接", "冷却塔", "散热", "氟化液", "制冷剂", "泵阀", "控制阀", "机箱", "浸没"], "mid/cooling"),
    # 电源供电
    (["电源", "BBU", "UPS", "HVDC", "VDC", "PDU", "母线槽", "柴发", "磁性元件", "DrMOS", "GaN", "储能", "干式变压器", "配电"], "mid/power"),
    # PCB 与被动件
    (["PCB", "CCL", "覆铜板", "铜箔", "玻纤", "电子布", "电子纱", "MLCC", "被动元件", "载带", "电容", "磁材", "面板/玻璃基板"], "mid/pcb"),
    # 封装测试
    (["先进封装", "封装", "封测", "载板", "玻璃基板", "TGV", "Bumping", "2.5D", "Chiplet", "扇出", "键合", "管壳", "WLCSP", "SiP"], "up/package"),
    # 设备与 EDA
    (["刻蚀", "薄膜沉积", "炉管", "清洗", "CMP", "电镀设备", "减薄", "光刻", "涂胶显影", "量测", "检测", "测试", "探针", "划片", "固晶", "离子注入", "零部件", "真空", "石英", "LIDE", "MBE", "激光加工", "EDA", "设备", "仪器"], "up/equipment"),
    # 材料
    (["光刻胶", "特气", "电子气体", "氪气", "硅烷", "DCS", "WF6", "湿电子化学品", "硫酸", "磷酸", "氢氟酸", "BOE", "超纯水", "UPW", "抛光树脂", "RO膜", "靶材", "硅片", "SiC", "碳化硅", "衬底", "塑封料", "底填胶", "硅微粉", "前驱体", "掩膜版", "光罩", "红磷", "磷化铟", "InP", "GaAs", "镓", "锗", "铟", "药水", "电镀液", "焊料", "助焊剂", "空分", "稀有气体", "工艺系统", "材料"], "up/material"),
    # 芯片
    (["GPU", "ASIC", "CPU", "SoC", "FPGA", "RISC-V", "交换芯片", "以太网", "算力芯片", "模拟芯片", "电源芯片", "代工", "晶圆", "IP"], "up/chip"),
    # 存储
    (["HBM", "存储", "内存", "SSD", "MRAM", "相变", "DRAM"], "up/memory"),
    # 服务器整机
    (["服务器", "整机", "ODM", "交换机", "AI硬件", "BIOS", "BMC"], "down/server"),
    # IDC
    (["IDC", "运营", "算力租赁", "算力运维", "矿转", "云"], "down/idc"),
]

NODE_NAMES = {
    "up/chip": "算力芯片与代工", "up/memory": "存储与 HBM 配套", "up/package": "先进封装与测试",
    "up/equipment": "半导体设备与 EDA", "up/material": "半导体材料", "mid/optical": "光模块与光芯片",
    "mid/copper": "铜连接与连接器", "mid/pcb": "PCB·CCL 与被动件", "mid/power": "电源与供电",
    "mid/cooling": "液冷与散热", "down/server": "AI 服务器与整机柜", "down/idc": "IDC 与云·算力运营",
}

# 逐条人工修正（code -> node_id；None 表示不收）
OVERRIDE: dict[str, str | None] = {
    # —— 存储链里的参股/保荐/分销/蹭概念，不是产业链环节 ——
    "600999": None, "601066": None, "601995": None, "000333": None, "603867": None,
    "002180": None, "001287": None, "002895": None, "600096": None, "600078": None,
    "300055": None, "603200": None, "600935": None, "601618": None, "000807": None,
    "688376": None,  # 洁净室过滤设备，不算材料
    # —— 存储链按实际业务归位 ——
    "000021": "up/package", "600667": "up/package",          # 存储封测
    "300567": "up/equipment", "600641": "up/equipment",      # 量测 / 离子注入
    "688268": "up/material", "688627": "up/equipment",       # 特气 / 存储测试设备
    "688652": "up/equipment", "688727": "up/material",       # 工艺设备 / 前驱体
    "300302": "up/memory",                                   # 存储系统
    # —— 材料（光刻胶、特气、靶材、超纯水等） ——
    "300346": "up/material", "300398": "up/material", "300576": "mid/pcb",
    "300655": "up/material", "603306": "up/material", "603650": "up/material",
    "002975": "up/material", "002549": "up/material", "300263": "up/material",
    "300489": "up/material", "300706": "up/material", "600206": "up/material",
    "600208": "up/material", "600378": "up/material", "600703": "up/material",
    "603595": "up/material", "603690": "up/material", "603931": "up/material",
    "603938": "up/material", "605358": "up/material", "688106": "up/material",
    "688138": "up/material", "688146": "up/material", "688401": "up/material",
    "688466": "up/material", "688530": "up/material", "688545": "up/material",
    "688721": "up/material", "688733": "up/material", "002129": "up/material",
    "002407": "up/material", "002428": "up/material", "002617": "up/material",
    "002971": "up/material", "300172": "up/material", "300334": "up/material",
    "300487": "up/material", "300774": "up/material", "301092": "up/material",
    "600141": "up/material", "000920": "up/material", "603078": "up/material",
    "688300": "up/material", "688359": "up/material",       # 硅微粉 / 电子化学品
    "002023": "up/chip",                                    # 化合物半导体代工
    # —— 设备 ——
    "300480": "up/equipment", "300751": "up/equipment", "688328": "up/equipment",
    "002430": "up/equipment", "300540": "up/equipment", "603173": "up/equipment",
    "301095": "up/equipment", "301629": "up/equipment", "688661": "up/equipment",
    "688691": "up/equipment", "688729": "up/equipment", "688808": "up/equipment",
    "835179": "up/equipment",
    # —— 封装 ——
    "003031": "up/package", "600552": "up/package", "688820": "up/package",
    "300776": "up/package", "688720": "up/material",
    # —— 光 ——
    "688127": "mid/optical", "688195": "mid/optical", "688807": "mid/optical",
    # —— PCB ——
    "002288": "mid/pcb", "002859": "mid/pcb", "300196": "mid/pcb", "300408": "mid/pcb",
    "300285": "up/material",                                # MLCC 粉体
    # —— 从排除里捞回 ——
    "603296": "down/server",                                 # AI 服务器 ODM
    "002229": "down/idc", "600186": "down/idc",              # 算力租赁
    "301236": "down/server",                                 # 昇腾服务器
    "688515": "up/chip", "688536": "up/chip",                # 以太网 PHY / 模拟电源芯片
    "688809": "up/equipment", "688003": "up/equipment", "603283": "up/equipment",
    "688167": "mid/optical",                                 # 激光光学器件
    "688035": "up/material",                                 # 封装材料/底填胶
    "301128": "mid/cooling", "300547": "mid/cooling",        # 液冷测试治具 / 液冷管路
    "600110": "mid/pcb",                                     # 铜箔
    "688548": "up/material", "301286": "up/material", "603948": "up/material",
    "688676": "mid/power",                                   # 数据中心干式变压器
    # —— 最终修正：工程/面板/锂电铜箔等不属于本链 ——
    "603929": None,   # 洁净室工程
    "600707": None,   # 液晶面板/显示玻璃，不是 IC 载板玻璃
    "301511": None, "688388": None, "301150": None, "600110": None,  # 锂电铜箔
    "300776": "up/equipment",   # 光伏/激光设备
    "688549": "up/material",    # 湿电子化学品
    # —— 明确不收：端侧硬件/智驾/医疗/其他 ——
    "002594": None, "603341": None, "002920": None, "688326": None, "688036": None,
    "001314": None, "300622": None, "002273": None, "688212": None, "300551": None,
    "301379": None, "300638": None, "301099": None, "600745": None, "688187": None,
    "000733": None, "688411": None,
    "000158": None, "002065": None, "002230": None, "002657": None, "002843": None,
    "300229": None, "300339": None,
    # —— 参考站 segment 标粗、按主业归位的 A 股漏项 ——
    "002008": "up/equipment",   # 大族激光：PCB 激光钻孔/切割
    "600171": "up/chip",        # 上海贝岭：电源管理/计量芯片
    "688181": "up/material",    # 八亿时空：液晶/光刻胶树脂
    "688291": "up/equipment",   # 金橙子：激光加工控制系统
    "000070": "mid/optical",    # 特发信息：光纤光缆
    "600885": "mid/power",      # 宏发股份：继电器（服务器电源/配电）
    "688653": None,             # 康希通信：WiFi 射频前端，不是算力芯片
}

# 已在池内、但环节归错的，按主业纠正（参考站 segment 把设备/材料都塞进「先进封装」「AI服务器」）
NODE_FIX: dict[str, str] = {
    "002916": "mid/pcb",       # 深南电路：PCB
    "002409": "up/material",   # 雅克科技：电子特气/前驱体
    "300666": "up/material",   # 江丰电子：高纯溅射靶材
    "688535": "up/material",   # 华海诚科：塑封料/底填
    "688630": "up/equipment",  # 芯碁微装：直写光刻设备
    "688200": "up/equipment",  # 华峰测控：测试机
    "688037": "up/equipment",  # 芯源微：涂胶显影/清洗
    "300395": "up/material",   # 菲利华：石英玻璃材料
    "688233": "up/material",   # 神工股份：硅材料/硅零部件
    "688432": "up/material",   # 有研硅：硅材料
    "603688": "up/material",   # 石英股份：高纯石英砂
    "603690": "up/equipment",  # 至纯科技：高纯工艺系统
    "835179": "up/equipment",  # 凯德石英：石英件
    "300249": "mid/cooling",   # 依米康：机房温控
    "603912": "mid/cooling",   # 佳力图：机房精密空调
    "872808": "mid/cooling",   # 曙光数创：液冷
    "300499": "mid/cooling",   # 高澜股份：液冷
    "300846": "down/idc",      # 首都在线：IDC/云
}


def load_ref() -> list[dict]:
    raw = REF_FILE.read_text(encoding="utf-8")
    raw = raw[raw.index("{"):].rstrip().rstrip(";")
    return json.loads(raw)["stocks"]


def to_symbol(code: str) -> str | None:
    if code.startswith(("688", "689", "60", "90")):
        return f"{code}.SH"
    if code.startswith(("00", "30", "20")):
        return f"{code}.SZ"
    # 北交所（8xx / 4xx / 920）：东财 F10 主营取不到，占比无法核验，不进产业研究池
    return None


MARKET_CODE = {
    "美股": "US", "美股ADR": "US", "美股OTC": "US", "美股·OTC场外": "US", "美股/已退市": "US",
    "美股·已退市": "US", "台湾": "TW", "台股": "TW", "日本": "JP", "日股": "JP", "韩国": "KR",
    "港股": "HK", "德国": "EU", "欧洲": "EU", "瑞士": "EU", "法国": "EU", "英国": "EU",
    "瑞典": "EU", "比利时": "EU", "奥地利": "EU", "澳大利亚": "EU", "澳洲": "EU", "新加坡": "EU",
    "加拿大": "EU", "加拿大/美股": "EU", "韩国/未上市": "UNLISTED", "台湾/未上市": "UNLISTED",
    "日本/未上市": "UNLISTED", "日本/退市": "UNLISTED", "德国/未上市": "UNLISTED",
    "参考·已停产": "UNLISTED", "港股·已退市": "UNLISTED", "英国·已退市": "UNLISTED",
    "美股/已退市": "UNLISTED", "美股·已退市": "UNLISTED",
}
GONE = ("已退市", "未上市", "已停产")


def to_overseas_symbol(code: str, market: str) -> str:
    if code.endswith(".HK"):
        return code.split(".")[0].zfill(5) + ".HK"
    if "." in code:
        return code
    mc = MARKET_CODE.get(market, "EU")
    if mc == "US":
        return f"{code}.US"
    if mc == "KR":
        return f"{code}.KS"
    if mc == "TW":
        return f"{code}.TW"
    if mc == "HK":
        return code.zfill(5) + ".HK"
    if mc == "JP":
        return f"{code}.T"
    return code


def is_excluded_name(name: str) -> bool:
    """ST/*ST 个股不纳入产业研究池。"""
    n = (name or "").upper().replace(" ", "")
    return n.startswith(("ST", "*ST", "SST", "S*ST", "PT"))


def map_segment(seg: str) -> str | None:
    for kw in EXCLUDE:
        if kw in seg:
            return None
    for kws, node in RULES:
        for kw in kws:
            if kw in seg:
                return node
    return None


PREF = {"美股ADR": 3, "美股OTC": 4, "美股·OTC场外": 4}

# 海外个别按主业改归（参考站 segment 归类偏宽）
NAME_FIX = {
    "2CRSi": "down/server",      # 法国 AI 服务器
    "Uyemura": "up/material",    # 上村工业：电镀化学品
    "JX金属": "up/material",     # 靶材/铜箔/化合物半导体材料
    "Taiyo Holdings": "up/material",  # 太阳控股：阻焊油墨
}


def collect_overseas(stocks: list[dict]) -> list[dict]:
    """海外标的：按公司名去重（同名优先本土上市地，其次 ADR）。"""
    best: dict[str, dict] = {}
    for x in stocks:
        mk = x.get("market", "")
        if mk in ("A股", "A股·待上市", "ETF", "指数", "加密", "美股·查无此票"):
            continue
        if not mk:
            continue
        node = OVERRIDE[x["code"]] if x["code"] in OVERRIDE else map_segment(x.get("segment", ""))
        node = NAME_FIX.get(x["name"], node)
        if not node:
            continue
        rec = {
            "symbol": to_overseas_symbol(x["code"], mk), "name": x["name"], "node_id": node,
            "market": MARKET_CODE.get(mk, "EU"), "segment": x.get("segment", ""),
            "gone": any(g in mk for g in GONE),
        }
        old = best.get(x["name"])
        if old is None or PREF.get(mk, 0) < PREF.get(old["_raw_market"], 0):
            rec["_raw_market"] = mk
            if old is not None:
                rec["_raw_market"] = old["_raw_market"] if PREF.get(old["_raw_market"], 0) < PREF.get(mk, 0) else mk
            best[x["name"]] = rec
    return list(best.values())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="把待补清单写到指定文件")
    ap.add_argument("--apply", action="store_true", help="写入 ai_compute.json")
    ap.add_argument("--overseas", action="store_true", help="同时补入海外参考标的（evidence=reference）")
    args = ap.parse_args()

    stocks = load_ref()
    payload = json.loads(CHAIN_FILE.read_text(encoding="utf-8"))
    have = {c["symbol"].split(".")[0] for c in payload["companies"] if c["symbol"].endswith((".SH", ".SZ", ".BJ"))}

    cand: dict[str, dict] = {}
    for s in stocks:
        if not any(k in s.get("chain", "") for k in CHAIN_KEYWORDS):
            continue
        code = s["code"]
        if not re.fullmatch(r"\d{6}", code) or s.get("market") == "A股·待上市":
            continue
        if is_excluded_name(s.get("name", "")) or to_symbol(code) is None:
            continue  # ST/*ST 与北交所不进池
        cand.setdefault(code, s)

    todo, skipped = [], []
    for code, s in sorted(cand.items()):
        if code in have:
            continue
        node = OVERRIDE.get(code, map_segment(s.get("segment", "")))
        if code in OVERRIDE:
            node = OVERRIDE[code]
        if not node:
            skipped.append(s)
            continue
        todo.append({
            "code": code, "symbol": to_symbol(code), "name": s["name"], "node_id": node,
            "segment": s.get("segment", ""), "chain": s.get("chain", ""), "grade": s.get("grade", ""),
        })

    print(f"参考站候选 A 股 {len(cand)} 只 | 已收录 {len(have)} | 待补 {len(todo)} | 排除 {len(skipped)}")
    by_node: dict[str, list[dict]] = {}
    for t in todo:
        by_node.setdefault(t["node_id"], []).append(t)
    for node in NODE_NAMES:
        if node in by_node:
            print(f"\n[{node}] {NODE_NAMES[node]} +{len(by_node[node])}")
            for t in by_node[node]:
                print(f"   {t['code']} {t['name']:<6} | {t['segment']}")
    if skipped:
        print("\n--- 排除（不属于 AI 算力 12 环节）---")
        for s in skipped:
            print(f"   {s['code']} {s['name']:<6} | {s.get('chain','')} | {s.get('segment','')}")

    overseas = collect_overseas(stocks) if args.overseas else []
    if overseas:
        have_sym = {c["symbol"] for c in payload["companies"]}
        new_ov = [o for o in overseas if o["symbol"] not in have_sym]
        print(f"\n海外参考候选 {len(overseas)} 只（同名去重后），待补 {len(new_ov)}")
        by_node: dict[str, list[str]] = {}
        for o in new_ov:
            by_node.setdefault(o["node_id"], []).append(o["name"])
        for node, names in by_node.items():
            print(f"   [{node}] {len(names)}: " + "、".join(names[:12]) + (" …" if len(names) > 12 else ""))

    if args.json:
        Path(args.json).write_text(json.dumps({"todo": todo, "skipped": skipped, "candidate": len(cand)}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写出 {args.json}")

    if args.apply:
        for c in payload["companies"]:
            code = c["symbol"].split(".")[0]
            if code in NODE_FIX:
                c["node_id"] = NODE_FIX[code]
        existing = {c["symbol"] for c in payload["companies"]}
        added = 0
        for t in todo:
            if t["symbol"] in existing:
                continue
            payload["companies"].append({
                "symbol": t["symbol"], "name": t["name"], "node_id": t["node_id"], "role": "member",
                "evidence": "pending",
                "evidence_ref": f"参考站·{t['segment']}，本环节占比待补",
                "report_date": None, "market": "A", "has_quote": True, "updated_at": "2026-12-18",
            })
            added += 1
        if overseas:
            existing2 = {c["symbol"] for c in payload["companies"]}
            for o in overseas:
                if o["symbol"] in existing2:
                    continue
                tag = "（已退市/未上市，仅作历史位置参考）" if o["gone"] else ""
                payload["companies"].append({
                    "symbol": o["symbol"], "name": o["name"], "node_id": o["node_id"], "role": "reference",
                    "evidence": "reference",
                    "evidence_ref": f"参考站·{o['segment']}{tag}；海外，仅作位置参考，无行情与财务",
                    "report_date": None, "market": o["market"], "has_quote": False, "updated_at": "2026-12-18",
                })
                existing2.add(o["symbol"])
        payload["version"] = "0.3.2"
        payload["updated_at"] = "2026-12-18"
        CHAIN_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"已写入 {added} 条，合计 {len(payload['companies'])} 条")


if __name__ == "__main__":
    main()
