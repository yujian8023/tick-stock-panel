# 股权关联：股东身份分类（P6.3）

> 目标：把「谁在持股」讲清楚，而不是只有一个「产业 / 个人 / 产品机构」。
> 分类只做**身份画像**，本轮不改任何一条关联边的权重与条数。

## 1. 为什么不是「央企 / 地方国企 / 资管 / 创投 / 基金 / 个人」六类

这套划分方向对，但混了两个维度：

- 央企、地方国企、民营、外资 → **所有权属性**（谁最终拥有）
- 资管、创投、基金、保险、社保 → **主体性质 / 资金来源**（拿谁的钱、什么载体）

同一家主体在两个维度上各有取值，硬塞进一个枚举必然互相打架。典型：

- 「深圳市中广核汇联二号新能源股权投资合伙企业(有限合伙)」资金属性是 PE，所有权是央企；
- 「招商银行股份有限公司」既是银行，也是央企控股；
- 公募、私募证券、券商资管、保险资管、银行理财都叫「资管」，「基金」既可能是公募产品，也可能是 PE 载体。

因此落成 **两维 + 置信度**：

```
identity     主体性质   6 类
subtype      细分身份   18 类
ownership    所有权     central / local / private / foreign / unknown / na
confidence   判定依据   A=源字段直给  B=名称强规则  C=名称推断待核
```

## 2. 分类定义

### identity = person（个人）
| subtype | 标签 | 判定 |
| --- | --- | --- |
| natural_person | 个人 | 东财 `holder_type=个人`，或名称像自然人 |

### identity = industrial（产业资本）
| subtype | 标签 | 判定 |
| --- | --- | --- |
| central_soe | 央企 | 命中央企集团字号（长品牌允许包含匹配，短字号只做前缀） |
| local_soe | 地方国企 | 省/市名 + 国资语义（国资、城投、城建、交投、水务、控股集团…） |
| private_industrial | 民营产业 | 兜底 |
| foreign_industrial | 外资产业 | 名称含 `(香港)`、`LIMITED`、`Company`、`GmbH` 等 |

### identity = finance（金融 / 资管）
| subtype | 标签 | 判定 |
| --- | --- | --- |
| public_fund | 公募基金 | `证券投资基金`、ETF、指数基金、基金公司资管计划（**先排除「私募」**） |
| pe_vc | 私募/创投 | 私募、创业投资、股权投资、投资合伙企业、投资中心、产业基金 |
| insurance | 保险 | 保险产品、人寿/财险/保险资管 |
| social_security | 社保/年金 | 全国社保、基本养老、企业年金 |
| bank | 银行/理财 | 银行、农商行、理财子公司 |
| broker_am | 券商资管 | 证券公司、券商资管 |
| trust | 信托 | 信托计划、信托公司 |
| amc | 资管/AMC | 四大 AMC、地方资产管理公司、`XX资产管理` 产品 |
| foreign_inst | QFII/外资 | 高盛、摩根、UBS、STATE STREET 等 |

### identity = gov（政府 / 准政府）
| subtype | 标签 | 判定 |
| --- | --- | --- |
| gov_agency | 政府/国资监管 | 国资委、财政厅、人民政府、管委会、汇金、证金（名称含「基金/私募/资管」的除外） |

### identity = channel（通道）
| subtype | 标签 | 判定 |
| --- | --- | --- |
| custodian | 通道/托管 | 香港中央结算、中国证券登记结算、沪深港通 |

### identity = special（特殊载体）
| subtype | 标签 | 判定 |
| --- | --- | --- |
| esop | 员工持股 | 员工持股计划、职工持股会、工会委员会 |
| special_account | 特殊账户 | 破产处置专户、回购专用、做市/约定购回专户、证券账户 |

## 3. 判定顺序（踩过的坑）

1. 个人 → 通道 → 外资 → 员工持股 → 社保 → 政府 → AMC → 特殊账户 → **私募** → 公募 → 保险 → 信托 → PE/VC → 券商 → 银行 → 产业（再分所有权）
2. 所有权判定：**先央企（长品牌包含 + 短字号前缀）→ 再地方国企 → 最后外资**。顺序反了「深圳市中广核汇联…」会被「深圳市」判成地方国企。
3. 短字号（中核、中航、大唐、华润…）只做前缀匹配，避免「中核钛白」这类误判；长品牌（中国广核、招商局、中储粮…）才允许包含。
4. 「私募」必须排在公募之前，否则「XX私募证券投资基金」会被 `证券投资基金` 吃掉。
5. `工会` 不能单独算员工持股，否则「大连市总工会劳动服务公司」这类集体企业会被误判。
6. 政府判定要排除名称含「基金 / 私募 / 资管」的产品名（「河南国有资本运营集团私募基金管理有限公司-…」不是国资监管机构）。
7. 名称只用于 C 级推断；推断不出所有权就写 `unknown`，不硬猜。

## 4. 当前分布（2026-09-30，39,261 个图谱节点）

| identity | 节点数 | 主要 subtype |
| --- | --- | --- |
| person | 21,946 | natural_person 21,946 |
| industrial | 10,099 | private_industrial 8,666 / local_soe 755 / foreign_industrial 381 / central_soe 297 |
| finance | 6,288 | pe_vc 3,784 / public_fund 1,029 / amc 827 / social_security 181 / trust 166 / insurance 147 / foreign_inst 84 / broker_am 54 / bank 16 |
| special | 592 | esop 488 / special_account 104 |
| channel | 271 | custodian 271 |
| gov | 65 | gov_agency 65 |

已知偏差：

- ~~央企/地方国企数量偏少（297 / 755），因为只靠字号推断，未接国资委名录；下一步做 `soe_registry.parquet`。~~
  已完成（P6.5 / P6.6）：`soe_registry.py` 收录央企 101 + 31 省 690 家，共 791 条，命中即 B 级，节点升至 342 / 941，见 [equity-soe-registry.md](./equity-soe-registry.md)。
- `amc` 口径偏宽（凡「资产管理」都进来），符合「宁可留干扰项」的取舍，但会混入保险资管、券商资管产品。
- 高校基金会、医院等暂落在 `private_industrial`，未单列。

## 5. 接口与前端

`GET /api/equity/linkage?symbol=...` 的 `holders[]` 新增：

```json
{
  "holder_name": "中广核核技术应用有限公司",
  "node_type": "industrial",
  "node_type_label": "产业",
  "identity": "industrial",
  "identity_label": "产业资本",
  "subtype": "central_soe",
  "subtype_label": "央企",
  "ownership": "central",
  "ownership_label": "央企"
}
```

前端「十大股东 / 十大流通股东」表：股东名后面的灰字从 `产业` 换成细分身份（央企、民营产业、私募/创投、资管/AMC、通道/托管…）；当 `ownership` 是 central/local 且与 subtype 标签不重复时，再补一个描边小标签。

`/api/equity/stats` 的 `identity_counts` / `subtype_counts` 可用于做分布看板。

## 6. 验证

- 单测：`backend/tests/test_equity_graph.py::test_holder_taxonomy_two_axes`，覆盖 16 个历史误判与长尾样本（STATE STREET 空格、Cambridge 大小写、投资中心/合伙企业、中信兴业、新余钢铁、中广核汇联、湘江资管、总工会劳动服务公司、中央汇金等）。
- 图谱重建后 15,585 条边、2,877 只有关联不变；`equity_link_audit.py` 结构一致性 15,585/15,585，missing/extra/weight/evidence 全 0。
- 页面实测 `000881.SZ`：中广核核技术应用→央企、中广核资本控股→央企、长沙湘江资产管理→资管/AMC、香港中央结算→通道/托管、青岛惠鑫投资合伙企业→私募/创投。

## 7. 下一步

1. ~~`data/equity/soe_registry.parquet`：国资委央企名录 + 各省国资委出资企业名录，替换字号推断。~~
   已完成（P6.5）：改为 Python 模块 `backend/app/services/soe_registry.py`（便于随代码版本化与单测），不落 parquet。
2. ~~`equity_graph._finance_layer` 从「名称 token 判 PE/VC」切到 `subtype`~~ —— 已完成（P6.4，见 `equity-linkage-p6.md` §10）：按 `pe_vc/amc/broker_am/trust/bank` 判，边数 15,585 → 18,393，强边 2,377 不变。
3. 用 `identity` 做关联权限：通道/QFII 不成边、公募/保险/社保不成边（当前已按名称排除，改成按 subtype 更稳）。
4. 用户提出的「集团成员企业表」仍待接：301516 中远通（深圳核电实业 31.97%）这类实控人字段漏披露的，需要靠集团成员表补。
