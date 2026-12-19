"""股东身份分类（两维：主体性质 × 所有权属性）。

背景：原来 `classify_holder` 只有 person/channel/qfii/product/gov/industrial 六类，
把「公募基金、私募、PE/VC、保险、社保、银行、券商资管、信托、AMC、外资」
全塞进 product，把「央企、地方国企、民营、外资产业」全塞进 industrial，
既不完整，也没法给关联层定权重。

本模块输出四个字段：
  identity    主体性质：person / industrial / finance / gov / channel / special
  subtype     细类：见 SUBTYPE_LABELS
  ownership   所有权属性：central / local / private / foreign / unknown / na
  confidence  判定来源：A=源字段直给，B=名称规则，C=推断（需人工/外部名录复核）

原则：
  1. 先用东财 F10 的 holder_type（26 类），它比名称可靠；
  2. 名称规则只做兜底，且优先「前缀匹配」，避免「中核钛白」这类误判；
  3. 央企/地方国企没有官方名录前只能算 C 级，宁可标 unknown 也不硬猜。
"""

from __future__ import annotations

import re
import unicodedata

IDENTITY_LABELS = {
    "person": "个人",
    "industrial": "产业资本",
    "finance": "金融资本",
    "gov": "政府/国资监管",
    "channel": "通道/托管",
    "special": "特殊主体",
}

SUBTYPE_LABELS = {
    "natural_person": "个人",
    "central_soe": "央企",
    "local_soe": "地方国企",
    "private_industrial": "民营产业",
    "foreign_industrial": "外资产业",
    "public_fund": "公募基金",
    "pe_vc": "私募/创投",
    "insurance": "保险",
    "social_security": "社保/年金",
    "bank": "银行/理财",
    "broker_am": "券商资管",
    "trust": "信托",
    "amc": "资管/AMC",
    "foreign_inst": "QFII/外资",
    "gov_agency": "政府/国资监管",
    "custodian": "通道/托管",
    "esop": "员工持股",
    "special_account": "特殊账户",
    "unknown": "未分类",
}

OWNERSHIP_LABELS = {
    "central": "央企",
    "local": "地方国企",
    "private": "民营",
    "foreign": "外资",
    "unknown": "所有权待核",
    "na": "不适用",
}


def _norm(name: str) -> str:
    s = unicodedata.normalize("NFKC", name or "")
    return re.sub(r"\s+", "", s)


# ---- 名称词表 -------------------------------------------------------------

# 托管/结算通道：代客持有，不代表任何投资观点
_CHANNEL = (
    "香港中央结算",
    "中央结算",
    "中国证券登记结算",
    "证券登记结算",
    "托管",
    "客户资金",
    "客户信用交易担保证券账户",
    "信用交易担保证券账户",
    "回购专用",
    "分行",
    "支行",
    "NOMINEES",
    "HKSCC",
    "代理人",
    "证券(香港)",
    "香港资产管理",
)

# 外资机构（QFII/主权基金/外资资管）。匹配前去空格并统一大写，
# 否则 "STATE STREET" 会被 _norm 去掉空格后永远匹配不上（历史 bug）。
_FOREIGN_INST = (
    "GOLDMAN",
    "MORGAN",
    "UBS",
    "BARCLAYS",
    "JPMORGAN",
    "J.P.",
    "CITIGROUP",
    "CITIBANK",
    "MERRILL",
    "CREDITSUISSE",
    "DEUTSCHE",
    "HSBC",
    "NOMURA",
    "STANDARDCHARTERED",
    "高盛",
    "摩根",
    "瑞银",
    "巴克莱",
    "花旗",
    "汇丰",
    "渣打",
    "野村",
    "德意志",
    "QFII",
    "投资局",
    "淡马锡",
    "TEMASEK",
    "GIC",
    "NORGES",
    "主权基金",
    "VANGUARD",
    "BLACKROCK",
    "FIDELITY",
    "INVESCO",
    "SCHRODER",
    "ABERDEEN",
    "STATESTREET",
)

# 政府与准政府
_GOV = (
    "国有资产监督管理",
    "国资委",
    "财政局",
    "财政厅",
    "人民政府",
    "管理委员会",
    "国务院",
    "国有资产经营",
    "中央汇金",
    "汇金",
    "中国证券金融",
)

# 资产管理公司（AMC）
_AMC = (
    "信达资产",
    "长城资产",
    "东方资产",
    "华融资产",
    "中信金融资产",
    "金融资产管理",
    "资产管理",  # 地方AMC/资管公司统一归此处，宁可留干扰项
)

# 公募基金 / ETF / 指数 / 集合资管（宽口径、指数化、团块型持仓）
_PUBLIC_FUND = (
    "证券投资基金",
    "交易型开放式",
    "ETF",
    "指数基金",
    "货币基金",
    "集合资产管理",
    "集合资产管理计划",
    "基金资产管理计划",
    "基金管理有限公司",
    "其他理财产品",
    "集合理财计划",
)

# 保险（公司自有资金 + 保险产品）
_INSURANCE = (
    "人寿",
    "财险",
    "养老险",
    "保险资产管理",
    "保险产品",
    "保险资金",
    "保险公司",
    "保险股份",
)

# 社保 / 年金 / 养老金
_SOCIAL = (
    "全国社会保障基金",
    "社保基金",
    "社会保障基金",
    "基本养老",
    "企业年金",
    "职业年金",
    "养老金产品",
)

# 银行 / 理财 / 财务公司
_BANK = ("银行", "理财", "财务公司")

# 券商 / 期货资管
_BROKER = ("证券公司", "证券股份", "证券有限", "期货", "证券资产管理")

# 信托
_TRUST = ("信托",)

# PE / VC：投资中心、投资合伙企业是长尾里最容易漏的一批
_PE_VC = (
    "创业投资",
    "股权投资",
    "投资合伙企业",
    "投资中心",
    "产业投资基金",
    "并购基金",
    "私募",
    "创投",
    "投资基金",
)

# 员工持股 / 工会
# 只认真正的持股载体；「工会」单独出现多半是「总工会劳动服务公司」这类集体企业
_ESOP = ("员工持股计划", "员工持股", "职工持股会", "持股计划", "工会委员会")

# 特殊账户
_SPECIAL = ("破产", "处置专用账户", "回购专用", "证券账户")

# 央企长品牌：允许「包含」匹配（如「深圳市中广核汇联二号…」）
_CENTRAL_SOE_STRONG = (
    "中国核工业",
    "中国广核",
    "中广核",
    "中国航天",
    "航天科技",
    "航天科工",
    "中国航空工业",
    "中国船舶",
    "中国兵器",
    "中国电子",
    "中国电科",
    "国家电网",
    "南方电网",
    "中国华能",
    "中国大唐",
    "中国华电",
    "国家电投",
    "国家能源投资",
    "中国石油",
    "中国石化",
    "中国海洋石油",
    "中国移动",
    "中国电信",
    "中国联通",
    "中国建筑",
    "中国铁建",
    "中国中铁",
    "中国交通建设",
    "中国中车",
    "中国通号",
    "中国铁物",
    "中国诚通",
    "中国国新",
    "中国五矿",
    "中国宝武",
    "中国建材",
    "中国医药",
    "中国远洋海运",
    "中远海运",
    "中国外运",
    "中国邮政",
    "中国烟草",
    "中国旅游",
    "中国商飞",
    "中国节能",
    "中国黄金",
    "中国稀土",
    "中国有色",
    "中国物流",
    "中国安能",
    "中国融通",
    "中国电气装备",
    "中国资源循环",
    "国家开发投资",
    "中国国投",
    "中国通用技术",
    "中国机械工业",
    "中国化学工程",
    "中国电力建设",
    "中国能源建设",
    "中国中化",
    "中国化工",
    "中国盐业",
    "中国农发",
    "中国林业",
    "中国保利",
    "中国信达",
    "中国东方",
    "中国长城资产",
    "中国华融",
    "中国航油",
    "中国航空油料",
    "中国航信",
    "中国航材",
    "中国国航",
    "中国中煤",
    "中国煤炭",
    "中国地质",
    "中国冶金",
    "中国钢研",
    "中国有研",
    "中国建研",
    "中国中检",
    "中国汽研",
    "中国乐凯",
    "中国普天",
    "中国信科",
    "中国华录",
    "招商局",
    "华侨城",
    "中储粮",
)

# 央企短字号：只做前缀匹配，避免「中核钛白」这类误判。
# 来源：国资委央企名录 + 财政部中央金融企业，只用于 ownership 初判（C 级）。
_CENTRAL_SOE = (
    "中国核工业",
    "中核",
    "中国广核",
    "中广核",
    "中国航天",
    "航天科技",
    "航天科工",
    "中国航空工业",
    "中航",
    "中国船舶",
    "中船",
    "中国兵器",
    "中国电子",
    "中国电科",
    "中电科",
    "国家电网",
    "南方电网",
    "中国华能",
    "华能",
    "中国大唐",
    "大唐",
    "中国华电",
    "华电",
    "国家电投",
    "国家能源投资",
    "中国石油",
    "中石油",
    "中国石化",
    "中石化",
    "中国海洋石油",
    "中海油",
    "中化",
    "中国移动",
    "中国电信",
    "中国联通",
    "中国建筑",
    "中国铁建",
    "中国中铁",
    "中国交通建设",
    "中交",
    "中国中车",
    "中国通号",
    "中国铁物",
    "国机",
    "中国诚通",
    "中国国新",
    "中国五矿",
    "五矿",
    "中铝",
    "中国宝武",
    "宝钢",
    "鞍钢",
    "中国建材",
    "中国医药",
    "国药",
    "华润",
    "招商局",
    "中粮",
    "中储粮",
    "中国远洋海运",
    "中远海运",
    "中国外运",
    "中国邮政",
    "中国烟草",
    "中国旅游",
    "中旅",
    "中国商飞",
    "中国节能",
    "中国黄金",
    "中国稀土",
    "中国有色",
    "中国物流",
    "中国安能",
    "中国融通",
    "中国电气装备",
    "中国资源循环",
    "国家开发投资",
    "中国国投",
    "中国通用技术",
    "中国机械工业",
    "中国化学工程",
    "中国电力建设",
    "中国能源建设",
    "中国电建",
    "中国能建",
    "中国中化",
    "中国化工",
    "中国盐业",
    "中国农发",
    "中国林业",
    "中国医药集团",
    "中国保利",
    "保利",
    "中信",
    "光大",
    "中国信达",
    "中国东方",
    "中国长城资产",
    "中国华融",
    "中国航油",
    "中国航空油料",
    "中国航信",
    "中国航材",
    "中国国航",
    "东方航空",
    "南方航空",
    "中国中煤",
    "中煤",
    "中国煤炭",
    "中国地质",
    "中国冶金",
    "中冶",
    "中国钢研",
    "中国有研",
    "中国建研",
    "中国中检",
    "中国汽研",
    "中国乐凯",
    "中国普天",
    "中国信科",
    "中国华录",
    "华侨城",
    "南光",
)

# 地方国企：地名 + 国资语义。无官方名录，标 C 级。
_LOCAL_SOE_TOKEN = (
    "国有资产",
    "国有资本",
    "国资",
    "城投",
    "城建",
    "交通投资",
    "交投",
    "水务",
    "水投",
    "能源集团",
    "产业投资",
    "发展集团",
    "控股集团",
    "投资集团",
    "投资控股",
    "建设投资",
    "建设发展",
    "产业发展",
    "开发投资",
    "金融控股",
    "文化旅游",
    "农业投资",
    "资本运营",
)

_PROVINCE_CITY = (
    "北京",
    "上海",
    "天津",
    "重庆",
    "河北",
    "山西",
    "辽宁",
    "吉林",
    "黑龙江",
    "江苏",
    "浙江",
    "安徽",
    "福建",
    "江西",
    "山东",
    "河南",
    "湖北",
    "湖南",
    "广东",
    "广西",
    "海南",
    "四川",
    "贵州",
    "云南",
    "西藏",
    "陕西",
    "甘肃",
    "青海",
    "宁夏",
    "新疆",
    "内蒙古",
    "大连",
    "青岛",
    "宁波",
    "厦门",
    "深圳",
    "苏州",
    "无锡",
    "常州",
    "南通",
    "徐州",
    "杭州",
    "南京",
    "武汉",
    "成都",
    "西安",
    "长沙",
    "郑州",
    "济南",
    "合肥",
    "福州",
    "南昌",
    "昆明",
    "贵阳",
    "南宁",
    "海口",
    "太原",
    "石家庄",
    "沈阳",
    "长春",
    "哈尔滨",
    "兰州",
    "西宁",
    "银川",
    "乌鲁木齐",
    "呼和浩特",
    "拉萨",
)

_FOREIGN_SUFFIX = ("(香港)", "(开曼)", "(BVI)", "LIMITED", "LTD", "INC", "CORP", "GMBH", "S.A.", "PLC")

# 机构名称关键词：出现这些就不再按「2~4 个汉字」判个人（如「中信证券」）
_ORG_HINT = (
    "公司",
    "集团",
    "合伙",
    "基金",
    "证券",
    "银行",
    "保险",
    "信托",
    "资产",
    "投资",
    "资本",
    "中心",
    "账户",
    "计划",
    "大学",
    "医院",
    "研究院",
    "工厂",
    "厂",
    "社",
    "所",
)


def _ownership(n: str, u: str) -> tuple[str, str]:
    """返回 (ownership, confidence)。名称只能推断，默认 C。

    顺序很重要：先认央企品牌（含前缀与强品牌包含），再判地方国企，
    最后才看外资后缀。否则「深圳市中广核汇联…」会先被「深圳市」判成地方国企。
    短字号（中核/中航/大唐…）只做前缀匹配，避免「中核钛白」这类误判；
    长品牌（中广核/招商局/华润…）才允许包含匹配。
    """
    # 0) 国企名录优先：命中即 B 级（名录来自国资委官方发布，见 soe_registry）
    try:
        from .soe_registry import lookup as _soe_lookup

        hit = _soe_lookup(n)
        if hit is not None:
            return hit.level, "B"
    except Exception:  # 名录缺失不应影响分类主流程
        pass
    for token in _CENTRAL_SOE_STRONG:
        if token in n:
            return "central", "C"
    for token in _CENTRAL_SOE:
        if n.startswith(token):
            return "central", "C"
    city_like = any(k in n for k in _PROVINCE_CITY) or bool(re.match(r"^[\u4e00-\u9fa5]{2,4}市", n))
    if (city_like or re.search(r"[省市县区]", n[:10])) and any(k in n for k in _LOCAL_SOE_TOKEN):
        return "local", "C"
    if any(k in u for k in _FOREIGN_SUFFIX) or re.search(r"\([A-Z]{2,}\)", n):
        return "foreign", "B"
    return "unknown", "C"


def classify_holder(name: str, holder_type: str | None = None) -> dict:
    """返回 {identity, subtype, ownership, confidence, label}。"""
    n = _norm(name)
    u = n.upper()
    ht = (holder_type or "").strip()

    def out(identity: str, subtype: str, ownership: str, confidence: str) -> dict:
        return {
            "identity": identity,
            "subtype": subtype,
            "ownership": ownership,
            "confidence": confidence,
            "label": SUBTYPE_LABELS.get(subtype, subtype),
        }

    # 1) 个人：源字段优先，其次「纯 2~4 汉字且不含机构词」
    if ht.startswith("个人"):
        return out("person", "natural_person", "na", "A")
    if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", n) and not any(k in n for k in _ORG_HINT):
        return out("person", "natural_person", "na", "B")

    # 2) 通道
    if any(t in u for t in _CHANNEL):
        return out("channel", "custodian", "na", "B")

    # 3) 外资机构
    if ht == "QFII" or any(t in u for t in _FOREIGN_INST):
        return out("finance", "foreign_inst", "foreign", "A" if ht == "QFII" else "B")

    # 4) 员工持股 / 工会
    if ht == "员工持股计划" or any(k in n for k in _ESOP):
        return out("special", "esop", "na", "A" if ht == "员工持股计划" else "B")

    # 5) 社保 / 年金
    if any(k in n for k in _SOCIAL) or ht in ("全国社保基金", "基本养老基金", "企业年金"):
        return out("finance", "social_security", "na", "A" if ht else "B")

    # 6) 政府 / 国资监管（基金产品名里常带「国有资本运营」，要排除）
    if any(k in n for k in _GOV) and not any(x in n for x in ("基金", "私募", "资管")):
        return out("gov", "gov_agency", "central" if "国务院" in n or "中央" in n else "local", "B")

    # 7) AMC
    if any(k in n for k in _AMC) or ht == "金融":
        own, _ = _ownership(n, u)
        return out("finance", "amc", own, "B")

    # 8) 特殊账户
    if any(k in n for k in _SPECIAL) or ht == "证券账户" or ht == "高校":
        return out("special", "special_account", "na", "A" if ht in ("证券账户", "高校") else "B")

    # 8.5) 私募（含「XX私募证券投资基金」，不能当公募）
    if "私募" in n:
        own, conf = _ownership(n, u)
        return out("finance", "pe_vc", own, "B")

    # 9) 公募基金
    if ht in ("证券投资基金", "基金资产管理计划", "集合理财计划", "其他理财产品"):
        return out("finance", "public_fund", "na", "A")
    if any(k in n for k in _PUBLIC_FUND):
        return out("finance", "public_fund", "na", "B")

    # 10) 保险
    if any(k in n for k in _INSURANCE) or ht in ("保险产品", "保险公司", "保险公司资产管理计划"):
        return out("finance", "insurance", "na", "A" if ht else "B")

    # 11) 信托
    if any(k in n for k in _TRUST) or ht in ("信托计划", "信托投资公司"):
        return out("finance", "trust", "na", "A" if ht else "B")

    # 12) PE / VC
    if ht == "私募基金" or any(k in n for k in _PE_VC):
        own, conf = _ownership(n, u)
        return out("finance", "pe_vc", own, "A" if ht == "私募基金" else "B")

    # 13) 券商 / 期货资管
    if ht == "证券公司" or any(k in n for k in _BROKER):
        return out("finance", "broker_am", "unknown", "A" if ht == "证券公司" else "B")

    # 14) 银行 / 理财
    if any(k in n for k in _BANK):
        return out("finance", "bank", "unknown", "B")

    # 15) 产业资本：再判所有权
    own, conf = _ownership(n, u)
    subtype = {
        "central": "central_soe",
        "local": "local_soe",
        "foreign": "foreign_industrial",
    }.get(own, "private_industrial")
    return out("industrial", subtype, own, conf)
