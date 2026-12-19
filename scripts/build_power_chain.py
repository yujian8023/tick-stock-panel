#!/usr/bin/env python3
"""生成「全球电力」链主数据（power.json）与取证关键词（power.keywords.json）。

口径：
- 分层用「源 / 网·储 / 荷」三段（复用三层轨道组件，标签换成电力语义）；储能与电网同在中段，因为它们
  都是「把电送到机柜」的中间环节，而不是发电或用电本身。
- 环节级 `metric_scope` 标注利润来源：product（产品）/ component（核心件）/ system（系统与工程）/ asset（资产运营）。
  资产运营类（核电运营、IDC 运营）三高不适用——利润由电价、折旧、利用率决定，不是毛利率。
- 公司级只放 A 股 + 少量海外龙头做「谁在做」的位置参考，不掺行情。

用法：
  python3 scripts/build_power_chain.py            # 生成/覆盖 power.json 与 keywords
  python3 scripts/build_power_chain.py --dry      # 只打印统计
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHAIN_DIR = ROOT / "backend/app/configs/industry_chains"
KW_DIR = ROOT / "configs/industry_chains"

VERSION = "0.2.0"
UPDATED = "2026-12-19"

# ---------------------------------------------------------------- 节点
# (node_id, name, tier, order, positioning, moat, moat_score, metric_scope, sangao_scope, note)
NODES = [
    # ① 源 · 发电侧
    (
        "src/gen_operator", "发电运营 · 核电 / 水电 / 火电", "up", 1,
        "卖电的资产端：核电给基荷与长协，水电给低成本调节，火电给调峰与容量支撑；AI 用电增量的最终落点是这三类机组的利用小时与电价",
        "厂址、环评与并网许可是硬门槛，牌照与存量机组稀缺；新建周期十年起，SMR 是 2030 年前后的增量",
        72, "asset", "na", "利润由上网电价、来水与煤价、利用小时与折旧决定，毛利率不是有效比较口径",
    ),
    (
        "src/nuclear_equip", "核岛与核级部件", "up", 2,
        "核级阀门、管材、电机与铸件，核准机组数量直接决定订单",
        "核安全级资质与二十年以上的供货业绩，新进入者拿不到核级证",
        78, "component", "full", None,
    ),
    (
        "src/gas_turbine", "燃气轮机与热端部件", "up", 3,
        "调峰与数据中心自备电站的主力，重型燃机国产化刚起步；热端叶片是价值量最集中的一段",
        "单晶叶片、热障涂层与冷却设计，材料和工艺双卡点；整机还卡在控制系统",
        85, "component", "full", None,
    ),
    (
        "src/wind", "风电与海风", "up", 4,
        "陆风平价后靠大兆瓦降本，海风看深远海与送出工程",
        "主轴承、叶片模具与海缆是三条独立卡点；整机厂议价能力弱于部件",
        62, "system", "partial", "整机按项目确认收入、毛利随交付节奏波动，三高只作参考",
    ),
    (
        "src/solar", "光伏与逆变器", "up", 5,
        "装机量最大的一块，但全链产能过剩；真正有定价权的是逆变器与储能耦合",
        "逆变器的并网算法与海外认证，组件环节壁垒已被产能抹平",
        58, "product", "partial", "组件环节利润随硅料价格大幅波动，三高只作参考",
    ),
    # ② 网·储 · 输配与调节
    (
        "grid/uhv", "特高压与主设备", "mid", 1,
        "把西部电送到东部算力集群，直流与柔直是跨区输电的唯一解",
        "换流阀、IGBT 与保护系统的成套能力，国网南网准入资质",
        76, "system", "full", None,
    ),
    (
        "grid/transformer", "变压器与配电", "mid", 2,
        "AIDC 单柜功率上台阶后，变压器与中压配电成为交付瓶颈，交期一度拉长到两年",
        "取向硅钢、非晶合金与大容量干变工艺；海外认证（UL/CE）决定能否供货北美",
        74, "product", "full", None,
    ),
    (
        "grid/automation", "电网自动化与调度", "mid", 3,
        "新能源高渗透后，调度与稳控系统从配套变成刚需",
        "调度主站与保护装置的入网检测、长期运行数据积累",
        70, "system", "full", None,
    ),
    (
        "sto/bess", "储能电芯与系统", "mid", 4,
        "平抑风光波动、给数据中心做备电，从「配储」变成「算电协同」的一环",
        "电芯循环寿命与一致性，系统级的消防与热管理是第二道门槛",
        68, "product", "full", None,
    ),
    (
        "sto/pcs", "PCS 与变流", "mid", 5,
        "储能与数据中心的功率变换环节，和光伏逆变器同源",
        "拓扑与控制算法、并网认证；大功率 PCS 的良率与散热设计",
        66, "product", "full", None,
    ),
    (
        "sto/fuel_cell", "燃料电池与 SOFC", "mid", 6,
        "长时供电的备选路线，SOFC 可直接给数据中心做分布式电源",
        "电堆材料与寿命，SOFC 的密封与热循环是核心工艺",
        72, "component", "partial", "示范项目多、商业化订单少，收入确认不稳定，三高只作参考",
    ),
    # ③ 荷 · 用电侧
    (
        "load/dc_power", "数据中心供配电", "down", 1,
        "从市电进线到机柜内的最后一段，HVDC 与 800V 高压直流是新方向",
        "大功率电源的效率与冗余设计，客户认证周期长、切换成本高",
        71, "product", "full", None,
    ),
    (
        "load/ups", "UPS 与备电", "down", 2,
        "断电瞬间的过渡，锂电替代铅酸后与储能技术重叠",
        "并机冗余与切换时间，金融与运营商客户的入网测试",
        58, "product", "full", None,
    ),
    (
        "load/idc_operator", "算电协同与 IDC 运营", "down", 3,
        "算力落地的场所，电价与 PUE 直接决定毛利，绿电长协是新的竞争点",
        "一线城市能耗指标与土地，绿电资源的锁定能力",
        64, "asset", "na", "利润由电价、上架率与折旧决定，毛利率不是有效比较口径",
    ),
]

# (src, dst, note)
EDGES = [
    ("src/nuclear_equip", "src/gen_operator", "核级部件供给机组"),
    ("src/gen_operator", "grid/uhv", "基荷电上网"),
    ("src/gas_turbine", "grid/uhv", "调峰与自备电上网"),
    ("src/wind", "grid/uhv", "风光并网"),
    ("src/solar", "grid/uhv", "风光并网"),
    ("grid/uhv", "grid/transformer", "跨区输电落到配网"),
    ("grid/uhv", "grid/automation", "换流与保护协同"),
    ("grid/automation", "grid/uhv", "调度指令下发"),
    ("grid/transformer", "load/dc_power", "中压配电进机房"),
    ("grid/transformer", "load/idc_operator", "园区供电"),
    ("sto/bess", "sto/pcs", "电芯配变流"),
    ("sto/pcs", "load/ups", "备电与平抑"),
    ("sto/pcs", "grid/transformer", "储能并网"),
    ("sto/fuel_cell", "load/dc_power", "分布式电源直供"),
    ("load/dc_power", "load/idc_operator", "机柜配电"),
    ("load/ups", "load/idc_operator", "断电保护"),
]

# ---------------------------------------------------------------- 公司
# (symbol, name, node_id, role)
A_SHARES = [
    # 发电运营（核电 / 水电 / 火电）
    ("601985.SH", "中国核电", "src/gen_operator", "leader"),
    ("003816.SZ", "中国广核", "src/gen_operator", "member"),
    ("600900.SH", "长江电力", "src/gen_operator", "leader"),
    ("600025.SH", "华能水电", "src/gen_operator", "member"),
    ("600886.SH", "国投电力", "src/gen_operator", "member"),
    ("600674.SH", "川投能源", "src/gen_operator", "member"),
    ("600011.SH", "华能国际", "src/gen_operator", "member"),
    ("600027.SH", "华电国际", "src/gen_operator", "member"),
    ("600795.SH", "国电电力", "src/gen_operator", "member"),
    ("600023.SH", "浙能电力", "src/gen_operator", "member"),
    ("002015.SZ", "协鑫能科", "src/gen_operator", "member"),
    ("001896.SZ", "豫能控股", "src/gen_operator", "member"),
    ("000543.SZ", "皖能电力", "src/gen_operator", "member"),
    # 核岛与核级部件
    ("601611.SH", "中国核建", "src/nuclear_equip", "member"),
    ("002438.SZ", "江苏神通", "src/nuclear_equip", "leader"),
    ("000777.SZ", "中核科技", "src/nuclear_equip", "member"),
    ("002318.SZ", "久立特材", "src/nuclear_equip", "member"),
    ("000922.SZ", "佳电股份", "src/nuclear_equip", "member"),
    ("601106.SH", "中国一重", "src/nuclear_equip", "member"),
    ("002366.SZ", "台海核电", "src/nuclear_equip", "member"),
    ("603699.SH", "纽威股份", "src/nuclear_equip", "member"),
    ("603169.SH", "兰石重装", "src/nuclear_equip", "member"),
    ("300470.SZ", "中密控股", "src/nuclear_equip", "member"),
    # 燃机与热端
    ("600875.SH", "东方电气", "src/gas_turbine", "leader"),
    ("601727.SH", "上海电气", "src/gas_turbine", "member"),
    ("600893.SH", "航发动力", "src/gas_turbine", "member"),
    ("603308.SH", "应流股份", "src/gas_turbine", "member"),
    ("000534.SZ", "万泽股份", "src/gas_turbine", "member"),
    ("300034.SZ", "钢研高纳", "src/gas_turbine", "member"),
    ("300855.SZ", "图南股份", "src/gas_turbine", "member"),
    ("605123.SH", "派克新材", "src/gas_turbine", "member"),
    ("600399.SH", "抚顺特钢", "src/gas_turbine", "member"),
    # 风电
    ("002202.SZ", "金风科技", "src/wind", "leader"),
    ("601615.SH", "明阳智能", "src/wind", "member"),
    ("300772.SZ", "运达股份", "src/wind", "member"),
    ("300443.SZ", "金雷股份", "src/wind", "member"),
    ("300850.SZ", "新强联", "src/wind", "member"),
    ("603218.SH", "日月股份", "src/wind", "member"),
    ("002487.SZ", "大金重工", "src/wind", "member"),
    ("002531.SZ", "天顺风能", "src/wind", "member"),
    ("002080.SZ", "中材科技", "src/wind", "member"),
    ("603606.SH", "东方电缆", "src/wind", "member"),
    # 光伏
    ("300274.SZ", "阳光电源", "src/solar", "leader"),
    ("601012.SH", "隆基绿能", "src/solar", "member"),
    ("600438.SH", "通威股份", "src/solar", "member"),
    ("002459.SZ", "晶澳科技", "src/solar", "member"),
    ("002129.SZ", "TCL中环", "src/solar", "member"),
    ("300763.SZ", "锦浪科技", "src/solar", "member"),
    ("605117.SH", "德业股份", "src/solar", "member"),
    ("688390.SH", "固德威", "src/solar", "member"),
    ("688599.SH", "天合光能", "src/solar", "member"),
    ("688223.SH", "晶科能源", "src/solar", "member"),
    ("300118.SZ", "东方日升", "src/solar", "member"),
    # 特高压
    ("600406.SH", "国电南瑞", "grid/automation", "leader"),
    ("000400.SZ", "许继电气", "grid/uhv", "member"),
    ("600312.SH", "平高电气", "grid/uhv", "leader"),
    ("601179.SH", "中国西电", "grid/uhv", "member"),
    ("600550.SH", "保变电气", "grid/uhv", "member"),
    ("002606.SZ", "大连电瓷", "grid/uhv", "member"),
    ("603530.SH", "神马电力", "grid/uhv", "member"),
    ("600089.SH", "特变电工", "grid/transformer", "member"),
    # 变压器与配电
    ("688676.SH", "金盘科技", "grid/transformer", "leader"),
    ("002922.SZ", "伊戈尔", "grid/transformer", "member"),
    ("301291.SZ", "明阳电气", "grid/transformer", "member"),
    ("002028.SZ", "思源电气", "grid/transformer", "member"),
    ("603191.SH", "望变电气", "grid/transformer", "member"),
    ("603861.SH", "白云电器", "grid/transformer", "member"),
    ("002706.SZ", "良信股份", "grid/transformer", "member"),
    ("601877.SH", "正泰电器", "grid/transformer", "member"),
    ("600885.SH", "宏发股份", "grid/transformer", "member"),
    # 电网自动化
    ("601126.SH", "四方股份", "grid/automation", "leader"),
    ("000682.SZ", "东方电子", "grid/automation", "member"),
    ("002339.SZ", "积成电子", "grid/automation", "member"),
    ("600131.SH", "国网信通", "grid/automation", "member"),
    ("002090.SZ", "金智科技", "grid/automation", "member"),
    # 储能电芯
    ("300750.SZ", "宁德时代", "sto/bess", "leader"),
    ("300014.SZ", "亿纬锂能", "sto/bess", "member"),
    ("300438.SZ", "鹏辉能源", "sto/bess", "member"),
    ("688063.SH", "派能科技", "sto/bess", "member"),
    ("002594.SZ", "比亚迪", "sto/bess", "member"),
    ("002074.SZ", "国轩高科", "sto/bess", "member"),
    ("688248.SH", "南网科技", "sto/bess", "member"),
    ("688411.SH", "海博思创", "sto/bess", "member"),
    # PCS
    ("300693.SZ", "盛弘股份", "sto/pcs", "leader"),
    ("300827.SZ", "上能电气", "sto/pcs", "member"),
    ("002169.SZ", "智光电气", "sto/pcs", "member"),
    ("603063.SH", "禾望电气", "sto/pcs", "member"),
    # 燃料电池
    ("000338.SZ", "潍柴动力", "sto/fuel_cell", "leader"),
    ("688339.SH", "亿华通", "sto/fuel_cell", "member"),
    ("688733.SH", "壹石通", "sto/fuel_cell", "member"),
    ("300408.SZ", "三环集团", "sto/fuel_cell", "member"),
    # 数据中心供配电
    ("002364.SZ", "中恒电气", "load/dc_power", "leader"),
    ("002518.SZ", "科士达", "load/dc_power", "member"),
    ("002851.SZ", "麦格米特", "load/dc_power", "member"),
    ("300870.SZ", "欧陆通", "load/dc_power", "member"),
    ("300820.SZ", "英杰电气", "load/dc_power", "member"),
    # UPS
    ("002335.SZ", "科华数据", "load/ups", "leader"),
    ("002733.SZ", "雄韬股份", "load/ups", "member"),
    ("300376.SZ", "易事特", "load/ups", "member"),
    # IDC 运营
    ("300442.SZ", "润泽科技", "load/idc_operator", "leader"),

    ("600845.SH", "宝信软件", "load/idc_operator", "member"),
    ("603881.SH", "数据港", "load/idc_operator", "member"),
    ("300383.SZ", "光环新网", "load/idc_operator", "member"),
    ("300738.SZ", "奥飞数据", "load/idc_operator", "member"),
]

# 海外只做「谁在做」的位置参考
OVERSEAS = [
    ("GEV.US", "GE Vernova", "src/gas_turbine", "US"),
    ("ENR.DE", "Siemens Energy", "src/gas_turbine", "EU"),
    ("7011.T", "Mitsubishi Heavy", "src/gas_turbine", "JP"),
    ("BWXT.US", "BWX Technologies", "src/nuclear_equip", "US"),
    ("6502.T", "Toshiba", "src/nuclear_equip", "JP"),
    ("CEG.US", "Constellation Energy", "src/gen_operator", "US"),
    ("IBE.MC", "Iberdrola", "src/gen_operator", "EU"),
    ("ENEL.MI", "Enel", "src/gen_operator", "EU"),
    ("D.US", "Dominion Energy", "src/gen_operator", "US"),
    ("DUK.US", "Duke Energy", "src/gen_operator", "US"),
    ("SO.US", "Southern Company", "src/gen_operator", "US"),
    ("TLN.US", "Talen Energy", "src/gen_operator", "US"),
    ("015760.KS", "Korea Electric Power", "src/gen_operator", "KR"),
    ("VST.US", "Vistra", "src/gen_operator", "US"),
    ("NEE.US", "NextEra Energy", "src/gen_operator", "US"),
    ("OKLO.US", "Oklo", "src/gen_operator", "US"),
    ("SMR.US", "NuScale Power", "src/gen_operator", "US"),
    ("VWS.CO", "Vestas", "src/wind", "EU"),
    ("ORSTED.CO", "Orsted", "src/wind", "EU"),
    ("FSLR.US", "First Solar", "src/solar", "US"),
    ("ENPH.US", "Enphase", "src/solar", "US"),
    ("SU.PA", "Schneider Electric", "grid/transformer", "EU"),
    ("ETN.US", "Eaton", "grid/transformer", "US"),
    ("ABBN.SW", "ABB", "grid/uhv", "EU"),
    ("6501.T", "Hitachi", "grid/uhv", "JP"),
    ("PRY.MI", "Prysmian", "grid/uhv", "EU"),
    ("NKT.CO", "NKT", "grid/uhv", "EU"),
    ("PWR.US", "Quanta Services", "grid/automation", "US"),
    ("TSLA.US", "Tesla", "sto/bess", "US"),
    ("FLNC.US", "Fluence", "sto/bess", "US"),
    ("006400.KS", "Samsung SDI", "sto/bess", "KR"),
    ("S92.DE", "SMA Solar", "sto/pcs", "EU"),
    ("SEDG.US", "SolarEdge", "sto/pcs", "US"),
    ("BE.US", "Bloom Energy", "sto/fuel_cell", "US"),
    ("FCEL.US", "FuelCell Energy", "sto/fuel_cell", "US"),
    ("VRT.US", "Vertiv", "load/dc_power", "US"),
    ("LR.PA", "Legrand", "load/dc_power", "EU"),
    ("2308.TW", "Delta Electronics", "load/ups", "TW"),
    ("EQIX.US", "Equinix", "load/idc_operator", "US"),
    ("DLR.US", "Digital Realty", "load/idc_operator", "US"),
    ("GDS.US", "万国数据", "load/idc_operator", "US"),
    ("VNET.US", "世纪互联", "load/idc_operator", "US"),
]

KEYWORDS = {
    "_ban": ["房地产", "家用电器", "汽车", "手机", "白酒", "食品", "贸易", "物流", "纺织",
             "传媒", "游戏", "银行", "保险", "证券", "旅游", "教育", "农业", "养殖", "医药",
             "医疗", "军工", "船舶", "航空运输", "消费电子", "智慧生活", "饲料", "煤炭销售"],
    "src/gen_operator": ["核电", "核能", "销售电力", "电力销售", "上网电量", "水力发电", "水电",
                         "火力发电", "火电", "发电业务", "电力生产", "售电", "发电量", "供热", "热电",
                         "电力", "发电", "电力热力"],
    "src/nuclear_equip": ["核级", "核岛", "核电、核化工", "核安全", "核电工程", "核电锻件", "压力容器",
                          "堆内构件", "核电管道", "核电泵", "阀", "管材", "无缝管", "焊接管", "主管道",
                          "铸件", "核级电机", "密封件", "机械密封", "核能设备"],
    "src/gas_turbine": ["燃气轮机", "燃机", "气电", "叶片", "高温合金", "变形高温合金", "合金制品",
                        "热端", "精密铸件", "锻件", "航空发动机", "能源装备", "泵及阀门", "特钢"],
    "src/wind": ["风机", "风电", "塔筒", "海缆", "风电机组", "主轴", "风电轴承", "法兰", "桩基",
                 "导管架", "管桩", "叶片", "风电场", "球墨铸铁", "海底电缆"],
    "src/solar": ["光伏", "组件", "硅片", "逆变器", "太阳能", "电池片", "硅料", "多晶硅",
                  "单晶硅", "组串式"],
    "grid/uhv": ["特高压", "换流阀", "直流输电", "开关", "组合电器", "输电", "输配电", "变配电",
                 "智能电表", "绝缘子", "套管", "复合绝缘", "外绝缘", "输变电", "电抗器",
                 "避雷器", "换流变"],
    "grid/transformer": ["变压器", "变压设备", "干变", "箱变", "输配电及控制设备", "电气设备系列",
                         "中压", "开关柜", "低压电器", "断路器", "继电器", "接触器", "配电开关",
                         "电气设备", "配电电器", "终端电器", "控制电器"],
    "grid/automation": ["调度", "自动化", "继电保护", "配网", "稳控", "电网智能", "二次设备",
                        "配用电", "变配电", "电力信息化", "电网数字化", "电力数字化",
                        "能源互联网", "虚拟电厂", "调度自动化", "配网自动化"],
    "sto/bess": ["储能", "电芯", "pack", "储能电池", "储能系统", "大储"],
    "sto/pcs": ["pcs", "变流", "逆变", "电能变换", "电能质量", "电控", "数字能源"],
    "sto/fuel_cell": ["燃料电池", "sofc", "电堆", "氢能", "膜电极"],
    "load/dc_power": ["数据中心", "服务器电源", "电源模块", "hvdc", "母线", "pdu", "供配电",
                      "高端电源装备", "机柜", "电源", "数据中心产品"],
    "load/ups": ["ups", "不间断电源", "备电", "蓄电池", "数据中心电源", "后备电源",
                 "数据中心", "高端电源装备"],
    "load/idc_operator": ["idc", "数据中心服务", "云计算", "算力", "机柜租赁", "上架率", "aidc",
                          "算力租赁"],
}

BAN = [
    "房地产", "家用电器", "汽车", "手机", "白酒", "食品", "贸易", "物流", "纺织",
    "传媒", "游戏", "银行", "保险", "证券", "旅游", "教育", "建筑装饰", "农业",
    "房屋建筑", "土木工程", "市政工程",
]


def build(dry: bool) -> None:
    node_ids = {n[0] for n in NODES}
    nodes = []
    for node_id, name, tier, order, positioning, moat, score, scope, sangao, sangao_note in NODES:
        level = {"up": 0, "mid": 1, "down": 2}[tier]
        nodes.append({
            "node_id": node_id,
            "name": name,
            "tier": tier,
            "level": level,
            "order": order,
            "positioning": positioning,
            "localization": "partial",
            "moat_score": score,
            "moat": moat,
            "substitution": {"stage": "partial", "note": ""},
            "verify": "",
            "metric_scope": scope,
            "sangao_scope": sangao,
            **({"sangao_note": sangao_note} if sangao_note else {}),
        })

    for s, d, _ in EDGES:
        assert s in node_ids and d in node_ids, (s, d)

    companies = []
    for symbol, name, node_id, role in A_SHARES:
        assert node_id in node_ids, (symbol, node_id)
        companies.append({
            "symbol": symbol, "name": name, "node_id": node_id, "role": role,
            "evidence": "pending", "evidence_ref": "待取证（东财 F10 主营构成）",
            "report_date": None, "market": "A", "has_quote": True, "updated_at": UPDATED,
        })
    for symbol, name, node_id, market in OVERSEAS:
        assert node_id in node_ids, (symbol, node_id)
        companies.append({
            "symbol": symbol, "name": name, "node_id": node_id, "role": "reference",
            "evidence": "reference", "evidence_ref": "海外/未在 A 股上市，仅作位置参考，无行情与财务",
            "report_date": None, "market": market, "has_quote": False, "updated_at": UPDATED,
        })

    payload = {
        "chain_id": "power",
        "name": "全球电力产业链",
        "version": VERSION,
        "status": "draft",
        "updated_at": UPDATED,
        "chain_tier": "main",
        "views": ["tier"],
        "notes": (
            "全球电力链按「源 / 网·储 / 荷」三段组织：发电侧决定电从哪来，输配与调节把电送到机柜，"
            "用电侧是 AI 的真实负荷。资产运营环节（发电运营、IDC 运营）三高不适用——利润由电价、"
            "折旧与上架率决定，毛利率不是有效比较口径。A 股逐条核东财 F10 主营构成，海外仅作位置参考。"
        ),
        "tiers": [
            {"key": "up", "label": "源 · 发电侧", "hint": "核电、水电、火电、燃机、风电、光伏，决定电从哪来、单位成本多少", "flow": "电上网"},
            {"key": "mid", "label": "网·储 · 输配与调节", "hint": "特高压与变压器把电送到机柜，储能与燃料电池平抑波动", "flow": "电进园区"},
            {"key": "down", "label": "荷 · 用电侧", "hint": "数据中心供配电、UPS 与算电协同，AI 的用电终点", "flow": "电进机柜"},
        ],
        "draft_fields": [],
        "nodes": nodes,
        "edges": [{"src": s, "dst": d, "relation": "supply", "note": n} for s, d, n in EDGES],
        "companies": companies,
    }

    print(f"节点 {len(nodes)} | 边 {len(EDGES)} | A 股 {len(A_SHARES)} | 海外 {len(OVERSEAS)}")
    by_node: dict[str, int] = {}
    for c in companies:
        by_node[c["node_id"]] = by_node.get(c["node_id"], 0) + 1
    for n in nodes:
        print(f"  {n['node_id']:20s} {n['name']:16s} {by_node.get(n['node_id'], 0):2d} 家")

    if dry:
        return
    out = CHAIN_DIR / "power.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (KW_DIR / "power.keywords.json").write_text(
        json.dumps(KEYWORDS, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"已写入 {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    build(ap.parse_args().dry)
