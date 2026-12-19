# 股权关联 P1：实控人落库 + 股东图谱

> 口径更新：P6.2（2026-12-19）后为 **15,585** 条边、**2,877** 只有关联（集团层 121 条、资管/创投持仓层 2,586 条），见 `docs/equity-linkage-p6.md` §9。

## 这一步做了什么

P0 只解决「股东明细有没有」。P1 解决「这些名字能不能连成网」：

1. **实控人快照**：全市场 5,932 只，东财 F10 `sjkzr`，5,515 只有实控人（93.0%），0 失败，117 秒。
2. **股东分类**：把十大股东名字归成 6 类，决定谁能参与关联、谁只是通道。
3. **关系生成**：三层边（同实控人 / 同国资实控人 / 共同产业股东），带证据文本与权重。
4. **落库**：`data/equity/graph.sqlite`，四张表，可直接被 API 与前端查询。

## 数据源

| 用途 | 接口 |
| --- | --- |
| 实控人 | `emweb.securities.eastmoney.com/PC_HSF10/ShareholderResearch/PageAjax?code=SH600519` → `sjkzr[0]`（`HOLDER_NAME` / `HOLD_RATIO`） |
| 股东明细 | 复用 P0 的 `financials/holders`（2026-09-30 期，113,190 行） |
| 行业 | `ext_data/ext_hy_em`（东财行业，5,931 只） |

`code` 参数是**交易所前缀 + 代码**（`SH600519` / `SZ000001` / `BJ8xxxxx`），写成 `600519SH` 会全部返回空。
无实控人是正常结果（中信证券、格力等），不算失败。

## 股东六分类

| 类型 | 判定 | 是否参与「共同股东」层 |
| --- | --- | --- |
| channel | 香港中央结算、HKSCC NOMINEES、客户资金、客户信用交易担保证券账户、托管 | 否 |
| qfii | 高盛/摩根/UBS/VANGUARD/BLACKROCK/投资局/主权基金等 | 否 |
| product | 证券投资基金、信托、资管计划、保险产品、组合、年金、理财 | 否 |
| gov | 国资委、财政、人民政府、管委会、中央汇金、证金公司、社保基金 | 否（实控人层单独处理） |
| person | `holder_type` 为个人 | 否（同名个人是噪音，「陈峰」出现在 29 只） |
| industrial | 其余产业资本 | **是** |

分类词表在 `equity_graph.py` 顶部，可继续加词；改动后重跑 `--build` 立即生效，无需重抓数据。

## 三层关系与权重

| 层 | 生成条件 | 基准权重 | 加成 |
| --- | --- | --- | --- |
| `controller` | 同一企业型实控人，集团 2 只起 | ≤10 只 1.0 / 11–30 只 0.75 / >30 只 0.4 | 同行业 +0.2（封顶 1.0） |
| `controller_gov` | 同一国资/政府实控人，集团 2–60 只 | 上述分档 × 0.5（≤10 只 0.5） | 同行业 +0.2 |
| `holder` | 同一产业股东共持 ≥2 只 | 0.6 / √(成员数−1) | 同行业 +0.2 |

两条硬规则：

- **国资集团超过 60 只不生成配对**：国务院国资委覆盖 186 只，两两配对 17,205 条等于「所有央企都相关」，
  没有信息量。这类只保留在 `stock_controller`（页面可展示「实控人：国务院国资委 · 集团 186 只」），不产生 peer 边。
- **集团越大权重越低**：同集团跨行业收益相关性只比随机高 0.06，不能当买卖信号；同集团且同行业高出 0.14，
  才值得作为联动证据。权重就是把这个结论写进数据。

## 落库

`data/equity/graph.sqlite`

| 表 | 内容 |
| --- | --- |
| `stock_controller` | symbol, controller_name, controller_ratio, layer, node_key（5,515 行） |
| `stock_holder` | 最新期十大股东明细 + node_key + node_type（113,190 行） |
| `holder_node` | 节点聚合：display_name, node_type, 覆盖股票数, 合计持股比例（39,261 个） |
| `stock_peer` | symbol_a, symbol_b, layer, evidence, weight（12,892 条，双向存边） |

`data/equity/controllers/part.parquet`：全市场实控人快照。
`data/equity/meta.json`：抓取与构建时间、失败数、各层边数。

## 实测结果（2026-09-30 期，2026-12-18 重建后）

| 指标 | 值 |
| --- | --- |
| 实控人有名 | 5,515 / 5,932（93.0%） |
| 实控人集团 ≥2 只 | 321 个（2–10 只 293 / 11–30 只 25 / 31–60 只 2 / >60 只 1）；其中企业型 194 个覆盖 621 只，国资型 127 个覆盖 961 只 |
| 最大集团 | 国务院国资委 186 只；上海国资委 50；山东 33；深圳/北京 26 |
| 关系边 | 12,892（controller 1,505 / controller_gov 5,051 / holder 6,336） |
| 有权重 ≥0.6 的强边 | 2,356 条 |
| 至少一个关联的股票 | 2,563 只（约 43%），平均 10.1 个关联 |
| 节点类型分布 | person 21,945 / industrial 11,940 / product 4,907 / channel 281 / gov 119 / qfii 69 |

抽查：

- `002179.SZ 中航光电` → 实控人「中国航空工业集团有限公司」，21 只成员，peer 权重 0.75。
- `600519.SH 贵州茅台` → 实控人「贵州省国资委」（5 只，0.5）；共同股东「茅台集团」（3 只，0.424）、
  「贵州金融控股」（2 只，0.6）。
- 任一股票的 `stock_peer` 里都查不到「香港中央结算」「GOLDMAN」等通道/QFII 噪音（已验证为 0 条）。

## 2026-12-18 重建：保险自有资金归类修正

P1 首次建库时边数 19,356。前端联调发现「瑞众人寿保险有限责任公司-自有资金」被归为 `industrial`
（名字里没有「保险产品/组合」等关键词），单节点覆盖 70 只标的，产生 C(n,2) 量级噪音边。

修正规则（`classify_holder`）：名字含「自有资金」且含 保险/人寿/财险/养老险 → `product`；
「高盛国际-自有资金」仍因命中 qfii 词表保持 `qfii`。

重建后：`pairs 16,407`（−2,949）、`by_layer controller 1,505 / controller_gov 5,051 / holder 9,851`、
`holder_rows 113,190`、`nodes 39,261`、`built_at 2026-12-18T16:13:02Z`，耗时 1.9 秒。

## 2026-12-19 清理：金融/托管股东不再算「共同产业股东」

P5 误连审计发现，券商、银行分支、保险、AMC、回购专用证券账户等被当成产业股东，
制造大量无意义的两两关系（广发证券单节点覆盖 36 只）。已扩充 `_PRODUCT_TOKENS` / `_CHANNEL_TOKENS`，
重新建库后 holder 边 9,851 → 6,336，总边 16,407 → 12,892；「国新投资」「山东省国有资产投资控股」
等国资投资平台仍保留 industrial。审计方法与相关性结论见 `docs/equity-linkage.md`。

## 命令

```bash
# 在容器内
python /app/scripts/equity_graph.py --sync-controllers   # 全市场实控人，约 2 分钟
python /app/scripts/equity_graph.py --build              # 重建 graph.sqlite，约 2 秒
python /app/scripts/equity_graph.py --explain 600519.SH  # 抽查
python /app/scripts/equity_graph.py --coverage           # 覆盖统计
```

## 验证

- 单测 5 组（分类样例、分层权重、噪音剔除、建库端到端、查询层）全部通过：`backend/tests/test_equity_graph.py`。
- 实盘跑通：实控人 0 失败；图谱 12,892 边（2026-12-19 清理后）；`explain` 抽查 3 只标的，证据文本与权重符合预期。
- 噪音回归：`stock_peer` 中通道/QFII 证据 0 条；国资巨型集团无 peer 边。

## 遗留

- ~~**P2**：`GET /api/equity/linkage?symbol=`、`/api/equity/groups`、管理员重建接口~~ → 已在 `docs/equity-linkage-p2p3.md` 落地。
- 关系只基于最新一期；历史期（用于「关系变化」）尚未生成，需要时按 `--period` 逐年构建。
- 转债与正股的股权关联（同一实控人）还没接，P4 做。
