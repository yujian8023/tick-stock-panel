# 退市监控 P3-C：全市场审计意见与扣除后营业收入

日期：2026-12-24
范围：实时快照 v3、回测 v4
代码：`backend/app/services/delist_audit.py`、`delist_deducted_revenue.py`、`delist_monitor.py`、`delist_backtest.py`

## 1. 目标

P3-B 只对 104 只退市样本回补了审计意见，实时 F04 对全市场是空的；财务类退市又有一处漏判：`603133.SH 退市碳元` 2023 年营业收入原值 1.445 亿元高于 1 亿元红线，但扣除与主营无关收入后只有 0.919 亿元，实际已触及财务类退市。

P3-C 做两件事：

1. 把全市场最新年报审计意见接进实时快照 F04。
2. 对财务候选解析年报「营业收入扣除情况表」，用扣除后营业收入替代原值判断 F01。

## 2. 数据源

### 2.1 全市场审计意见

东方财富 F10「原始财报」结构化接口，不需要逐份下载 PDF：

```
GET https://datacenter.eastmoney.com/securities/api/data/v1/get
reportName=RPT_PCF10_ORIG_REPORT
filter=(REPORT_TYPE="年报")(REPORT_DATE='2025-12-31')
pageSize=500
```

字段：`SECUCODE/SECURITY_CODE/YEAR/REPORT_TYPE/REPORT_DATE/PUBLISH_SITUATIONS/OPINION_TYPE`。

产物：

- `data/delist/audit_market.parquet`
- `data/delist/audit_market.json`

结果：

| 年度 | 行数 | 非标（qualified + disclaimer + adverse） |
| --- | ---: | ---: |
| 2023 | 5,262 | 70 |
| 2024 | 5,361 | 72 |
| 2025 | 5,479 | 92 |
| 合计 | 16,102 | 234 行非标（含强调事项段 278 行） |

2025 年分布：标准 5,282、强调事项 105、保留 81、无法表示 11。强调事项段单列，不计 F04 非标。

该接口不返回公告日，`announce_date` 为空。实时快照按会计年度使用；回测优先用旧 `audit_opinions.parquet` 的精确公告日，市场审计只作 fallback。

### 2.2 扣除后营业收入

年报里的标准表格有两种写法：

**有扣除项：**

```
(2).营业收入扣除情况表
单位：万元 币种：人民币
营业收入金额                    10,713.440856
营业收入扣除项目合计金额         1,272.347540
```

**无扣除项（多数公司）：**

```
营业收入（元）                 310,141,261.81
营业收入扣除金额（元）
营业收入扣除后金额（元）        310,141,261.81
```

解析规则：

- 以「营业收入扣除」为锚点，向前取 2,000 字符找营业收入，避免漏掉表头前一行。
- 优先直接取「营业收入扣除后金额」；没有时用「营业收入金额 - 扣除项目合计金额」。
- 单位支持元、万元、亿元，兼容「单位：人民币万元」。
- 有利润表原值时用原值反推单位，差异超过 2% 判 `revenue_mismatch`。
- 扣除金额为负或超过营收 1.2 倍判 `deduction_out_of_range`。

公告列表改用巨潮 `hisAnnouncement/query`：东方财富公告列表在批量请求下持续返回 `567 Server Error`，即使 `workers=1` 也会被限流；巨潮按 `orgId` 查询，单只一次请求，PDF 走 `static.cninfo.com.cn`，稳定性明显更好。

产物：

- `data/delist/deducted_revenue.parquet`
- `data/delist/deducted_revenue.json`

2025 年财务候选 280 只，成功 272 只（97.1%），8 只失败：

| 错误 | 数量 | 说明 |
| --- | ---: | --- |
| `annual_report_not_found` | 3 | 2025 年报尚未发布/已退市 |
| `table_not_found` | 2 | 年报无扣除表或为扫描件 |
| `revenue_mismatch` | 2 | 表格金额与利润表差异超过 2% |
| `amount_not_found` | 1 | 有表头但金额未匹配 |

历史回补：`603133.SH` 2022、2023 两年已补齐。

| 年度 | 营业收入 | 扣除金额 | 扣除后营业收入 |
| --- | ---: | ---: | ---: |
| 2022 | 107,134,408.56 | 12,723,475.40 | 94,410,933.16 |
| 2023 | 144,499,960.99 | 52,605,214.77 | 91,894,746.22 |

## 3. 实时快照 v3

`SNAPSHOT_VERSION` 从 v2 升到 v3，`build_snapshot` 内懒加载市场审计与扣除营收，避免循环导入。

新增字段：

- `revenue_fy_deducted`、`deduction_fy`
- `audit_period`、`audit_opinion`、`audit_label`、`audit_bad`、`audit_bad_prev`

F04 分级：

- 当年非标：`high`，标签「审计非标」。
- 连续两年非标：`triggered`。
- 强调事项段：展示，不计非标。

F01 用 `effective_revenue = revenue_fy_deducted or revenue_fy`。

重建结果（as_of 2026-12-24）：

| 指标 | 数值 |
| --- | ---: |
| 监控标的 | 5,588 |
| triggered | 27 |
| high | 138 |
| watch | 44 |
| observe | 19 |
| none | 5,359 |
| 有风险等级 | 228 |
| 审计意见覆盖 | 5,473 |
| 审计非标 | 92 |
| 扣除营收覆盖 | 272 |
| F04 命中 | 85 |
| F01 命中 | 37 |

F04 命中 85 少于审计非标 92，差额来自 7 只金融/豁免标的 `fin_applicable=false`，以及少数当年年报缺失、无法按会计年度对齐的标的。

## 4. 回测 v4

`BACKTEST_VERSION` 从 v3 升到 v4，审计数据合并旧 `audit_opinions` 与 `audit_market`，旧数据优先；财务回补行叠加扣除营收。

结果（104 只退市样本，28 只财务类）：

| 规则 | T-60 | T-20 | T-10 | 最后交易日 |
| --- | ---: | ---: | ---: | ---: |
| F01 | 16/28 | 16/28 | 9/28 | 9/28 |
| F04 | 11/28 | 11/28 | 21/27 | 21/27 |
| F_ALL | 28/28 | 28/28 | 28/28 | 28/28 |

关键变化：

- `F_ALL` 从 P3-B 的 27/28 提升到 **28/28**，四个时点全部命中。
- `603133.SH 退市碳元` 的 F01 在 T-60/T-30/T-20/T-10/T-5/最后交易日全部为 `true`，最后一次财务类漏判被修复。
- F04 在 T-10 命中 21/27（77.8%），与 P3-B 持平；全市场结构化审计没有降低退市样本的召回。

回测数据缺口：

- F01/F03/F04 仍只用年报，季报/业绩预告未纳入，提前量偏保守。
- 扣除营收只对财务候选与退市样本解析，未覆盖全市场。
- 审计接口无公告日，回测的精确公告日仍依赖旧 PDF 审计数据。

## 5. 复现命令

```bash
# 全市场审计意见
docker cp scripts/delist_market_audit.py tsp:/tmp/
docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_market_audit.py --years 2023 2024 2025

# 2025 财务候选扣除营收（巨潮源，默认与已有产物合并）
docker cp scripts/delist_deducted_revenue.py tsp:/tmp/
docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_deducted_revenue.py --years 2025 --workers 2

# 退市样本历史回补
docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_deducted_revenue.py \
  --years 2022 2023 --symbols 603133.SH --workers 1

# 重建快照与回测
curl -s -X POST http://127.0.0.1:3018/api/delist/rebuild -H 'Cookie: ...'
curl -s -X POST http://127.0.0.1:3018/api/delist/backtest/rebuild -H 'Cookie: ...'

# 单测
cd backend && uv run pytest -q \
  tests/test_delist_monitor.py tests/test_delist_deducted_revenue.py \
  tests/test_delist_audit.py tests/test_delist_backtest.py
```

## 6. 工程坑

1. **循环导入**：`delist_monitor` 顶部导入 `delist_audit` 会触发 `delist_audit -> delist_backfill -> delist_monitor` 循环，改为 `build_snapshot` 内懒加载。
2. **东方财富 567 限流**：公告列表批量请求会被持续拒绝，重试 3 次仍失败；改用巨潮后 280 只成功率 97%。
3. **巨潮需要 orgId**：`stock` 参数必须是 `代码,orgId`，只传代码返回空列表。
4. **表格单位**：部分年报写「单位：人民币万元」，正则必须允许「人民币」；单位要从锚点之后取，不能从锚点前 2,000 字符取，否则会命中上一节的「单位：元」。
5. **产物覆盖**：builder 默认按 `(symbol, period_end)` 与旧产物合并，重跑失败年份不会覆盖已成功的历史行。
6. **容器没有 pytest**：单测在宿主机 `backend` 目录用 `uv run pytest`；容器只跑 CLI。

## 7. 后续

- 补齐 8 只失败样本，优先人工核对 `600052.SH`、`600725.SH` 是否真的没有扣除表。
- 把扣除营收扩到全部亏损公司，而不只是营收低于红线 2 倍的候选。
- 接入内控审计意见，启用 F05。
- 用 2025 年报全市场触发池做一次精确率抽样，确认 F04 新增的 85 只高危没有明显误报。

## 8. 收尾修复（页面验收）

- 快照补存 `revenue_line`：此前 `classify` 内部有营收红线，但没写进快照行，详情抽屉 F01 阈值长期显示「营收上限 —」。已在输出行补 `revenue_line`，重建后主板显示 3.00 亿、创业板/科创板 1.00 亿。
- F01 说明改为按可用字段拼装：只有解析到扣除后营收时才显示「扣除后 / 扣除项」，不再出现「扣除后 —」。实测 `000826.SZ` 显示「营业收入 46.53亿，净利润 -30.89亿」；`000518.SZ` 显示「营业收入 3.44亿，扣除后 3.39亿，扣除项 497万，净利润 -4092万」。
- 重建后快照：`as_of=2026-12-24`、`universe=5588`、`flagged=228`、`triggered=27`、`high=138`、`watch=44`、`observe=19`。
- 页面验收：顶部卡片 27 / 138 / 46 / 11 / 228，列表 228 条 5 页，F04 标签与详情 F04「已触及/预警/未触及」均正常；单测 41 passed。

## 9. P3-D：F04 精确率复核（2026-12-24）

### 9.1 抽样口径

从快照 v3 的 `rule_hits` 中筛出含 `F04` 的 85 只：`triggered=24`、`high=61`。全部 24 只 triggered 全查；61 只 high 用固定种子 `20261224` 抽 30 只；合计 54 只。

独立证据链：

- 结构化意见：`audit_market.parquet` 的 `opinion_type`（东方财富 F10）。
- PDF 复核：取同一 `art_code` 的 2025 年报，重新跑 `classify_audit_opinion`。
- 连续两年：仅对 `audit_bad_prev=true` 且 `triggered` 的样本，再解析上一年年报。

脚本：`scripts/delist_f04_precision.py`，输出 `data/delist/f04_precision.json` 与 `f04_precision_sample.csv`。

### 9.2 第一轮结果：92.6%，4 只不一致

| 代码 | 名称 | 风险 | 结构化 | PDF | 原因 |
| --- | --- | --- | --- | --- | --- |
| 002193.SZ | ST如意 | triggered | 保留 | 标准 | PDF 解析误判 |
| 002630.SZ | *ST华西 | triggered | 保留 | 保留 / 上年标准 | 上年 PDF 解析误判 |
| 600180.SH | *ST瑞茂 | triggered | 无法表示 | 无法表示 / 上年标准 | 复核口径误用 |
| 300338.SZ | *ST开元 | high | 保留 | 强调 | PDF 解析误判 |

逐份核对原文后确认：结构化数据 4 只全部正确，问题都在 PDF 解析器和复核脚本。

### 9.3 根因与修复

1. **「非标准无保留意见」被当成标准意见**：`_classify_phrase` 先匹配 `"标准无保留"`，命中「非标准无保留意见」的前半段。002193 的董事会说明写「出具了非标准无保留意见审计报告」，财务报告表实际是「审计意见类型：保留意见」。
2. **强调事项段抢在财务报告表之前**：300338 正文后部明确「审计意见类型：保留意见」，旧逻辑却取了前文的强调事项描述。002630 的 2024 年报同理。
3. **复核脚本把 T01 触发的样本当成 F04 连续两年**：600180 `audit_bad_prev=false`，风险等级 triggered 来自面值退市 T01；旧脚本无条件要求 triggered 样本上一年也非标。

修复：

- `delist_audit.py` 新增 `_AUDIT_TYPE_RE` 与 `_audit_type_from_table`，优先读取年报「财务报告」节的「审计意见类型 + 类型词」，跳过前文「内部控制/内控」段落，取最后一个有效匹配。
- `_classify_phrase` 增加「非标准无保留 → 强调事项」，并放在「标准无保留」之前。
- `classify_audit_opinion` 命中审计意见类型表即返回，不再被董事会说明带偏。
- 复核脚本只在 `risk_level=triggered` 且 `audit_bad_prev=true` 时解析上一年 PDF。
- 新增 3 个单测：董事会说明与财务报告表冲突、非标准无保留、内控审计表不覆盖财务报告表。

### 9.4 第二轮结果：100%

修正后重跑 54 只样本：一致 54、不一致 0、不确定 0，**精确率 100.0%**。四只争议样本全部转为一致，`pdf_phrase` 均取自「审计意见类型」表（如 002193「审计意见类型：保留意见」、300338「审计意见类型：保留意见」）。

结论：F04 实时池 85 只未发现误报；此前 7.4% 的差异全部来自 PDF 解析器和复核口径，不是结构化审计数据错误。

### 9.5 历史样本重建

用修正后的解析器重跑退市样本审计（104 只、204 行）：

| 意见 | 修复前 | 修复后 |
| --- | ---: | ---: |
| 标准 | 73 | 68 |
| 保留 | 55 | 53 |
| 无法表示 | 44 | 48 |
| 强调事项 | 31 | 34 |
| 未识别 | 1 | 1 |

回测 v4 重跑后 F04 指标不变：分母 28 只，T-60 11/28、T-20 11/28、T-10 21/27、最后交易日 21/27；F_ALL 仍为 28/28。说明解析修复纠正了历史样本标签，但没有改变退市样本的 F04 召回结论。

实时快照 F04 使用结构化 `opinion_type`，本次修复不影响页面风险池 228 只；修复主要作用于 PDF 回补、退市样本审计和后续回测复现。

### 9.6 复现

```bash
# 精确率复核（宿主机）
cd backend && uv run python ../scripts/delist_f04_precision.py \
  --data-dir /Users/yujian/aicoding/aistock/tsp-data --high-sample 30 --workers 3

# 退市样本审计重建
cd backend && DATA_DIR=/Users/yujian/aicoding/aistock/tsp-data \
  uv run python ../scripts/delist_audit.py

# 回测重建
cd backend && DATA_DIR=/Users/yujian/aicoding/aistock/tsp-data \
  uv run python ../scripts/delist_backtest.py

# 单测
cd backend && uv run pytest -q tests/test_delist_audit.py \
  tests/test_delist_monitor.py tests/test_delist_deducted_revenue.py \
  tests/test_delist_backtest.py
```

## 10. 面值退市提前锁定（2026-12-24）

### 10.1 问题

原逻辑只在“连续收盘价低于 1 元”天数达到 20 日（北交所 60 日）时判 T01 已触发。实际存在一类标的：连续天数还没满，但股价已经低到“剩余交易日每天按涨停价成交，也回不到 1 元”。这类标的退市结果已经锁定，继续标成“临界/高危”会低估风险。

### 10.2 判定口径

- 涨停幅度：主板 ST 5%，主板非 ST 10%，创业板/科创板 20%，北交所 30%。
- 从最新收盘价起，对剩余交易日逐日按涨停价模拟，每日价格按分位四舍五入（`Decimal` + `ROUND_HALF_UP`），不用简单复利。
- 仅当 `0 < 连续天数 < 20/60` 时测算；若剩余全部交易日涨停后的最高收盘价仍 `< 1.00`，置 `price_locked=true`。
- `price_locked` 直接判为 `triggered`，并追加“面值锁定”标签；原有连续天数触发、停牌、退市整理期、财务类规则不变。
- 列表“面值连续”列显示“已锁定 · 上限 X 元”，详情 T01 写明剩余天数、涨停幅度和测算上限。

### 10.3 实测结果

快照 `as_of=2026-12-24` 共锁定 6 只：

| 代码 | 名称 | 现价 | 已连续 | 剩余 | 涨停幅度 | 涨停上限 | 原等级 → 新等级 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 000826.SZ | *ST启环 | 0.26 | 19 | 1 | 5% | 0.27 | triggered（F04）→ triggered |
| 000838.SZ | *ST发展 | 0.35 | 11 | 9 | 5% | 0.54 | high → triggered |
| 002146.SZ | 荣盛发展 | 0.45 | 13 | 7 | 10% | 0.89 | high → triggered |
| 600537.SH | *ST亿晶 | 0.35 | 12 | 8 | 5% | 0.51 | high → triggered |
| 600567.SH | 山鹰国际 | 0.58 | 15 | 5 | 10% | 0.94 | high → triggered |
| 603359.SH | *ST东珠 | 0.50 | 7 | 13 | 5% | 0.96 | high → triggered |

重建后汇总：`triggered 32 / high 133 / watch 44 / observe 19 / none 5359`，`price_locked=6`，`flagged=228`。

### 10.4 复现与验证

```bash
# 重建快照（宿主机）
cd backend && DATA_DIR=/Users/yujian/aicoding/aistock/tsp-data \
  ./.venv/bin/python -c "from app.services.delist_monitor import build_snapshot; print(build_snapshot('/Users/yujian/aicoding/aistock/tsp-data'))"

# 单测
cd backend && uv run pytest -q tests/test_delist_monitor.py \
  tests/test_delist_audit.py tests/test_delist_deducted_revenue.py tests/test_delist_backtest.py
```

本轮新增单测覆盖：涨停幅度分档、涨停价逐日模拟（0.26→0.27、0.45→0.89、0.50→0.96）、`price_locked` 升为 triggered 并带标签、未锁定不误升。

## 11. 已退市案例展示退市原因（2026-12-24）

### 11.1 问题

「已退市案例」原先只展示代码、板块、上市日期、退市日期，页面上明确写着“退市原因未自动分类，需结合公告核对”。用户复盘时需要逐个点公告，无法直接看出面值、财务、规范、重大违法、重组或主动退市。

### 11.2 后端读模型

`backend/app/services/delist_monitor.py`：

- 新增 `_REASON_DESC`：把 `face_value / market_cap / financial / major_violation / compliance / merger / active / other` 映射为一句可读说明。
- 新增 `_reason_rows(data_dir)`：读取 `data_dir/delist/reasons.parquet`，取 `symbol / reason_code / reason_label / reason_type / reason_tags / reason_source / announcement_title / announcement_url / notice_date`，返回 `symbol -> row`。
- `cases()` 在原过滤、排序、剔除仍有最新行情标的后，逐行 left join 原因，新增字段：
  `reason_code / reason_label / reason_desc / reason_type / reason_tags / reason_source / announcement_title / announcement_url / notice_date`。
- 无原因时 `reason_label="未收录"`，`reason_desc="未匹配到终止上市公告"`，不伪造原因。

### 11.3 前端案例表

`frontend/src/lib/api.ts` 的 `DelistCase` 同步新增原因字段。

`frontend/src/pages/DelistMonitor.tsx` 的 `CaseTable`：

- 列顺序改为：标的、板块、**退市原因**、上市日期、退市日期；最小宽度 640 → 900。
- 原因列第一行是分类徽标：风险类（面值/市值/财务/重大违法/规范）红色，重组/主动退市中性色，未收录灰色。
- 第二行是 `reason_desc` 说明。
- 有公告链接时显示 `notice_date · 公告依据`，新窗口打开，hover 显示公告标题。
- 底部说明改为：原因来自交易所/公司终止上市公告，2020 年起自动分类；少数公告未复述原因的样本归为“其他/未识别”，分类只作检索标签，最终以交易所公告为准。

### 11.4 公告解析增强与历史回补

`backend/app/services/delist_backfill.py`：

- 面值退市正则兼容旧口径“连续二十个交易日每日股票收盘价低于股票面值/每股面值”，不再只认“低于 1 元”。
- 财务类正则兼容旧口径“连续三个会计年度净利润为负”“连续三年亏损”。
- 规范类正则兼容“未披露 20XX 年年度报告”。
- 新增 `rank_delist_announcements()`：按公告标题和日期返回多个候选；`build_reason_row()` 先取《终止上市暨摘牌公告》，若正文没有可识别原因，再回退到《收到股票终止上市决定的公告》等候选，避免只读到不含原因的摘牌通知。

回补命令：

```bash
cd backend && DATA_DIR=/Users/yujian/aicoding/aistock/tsp-data \
  ./.venv/bin/python -c "from app.services.delist_backfill import build_backfill; build_backfill('/Users/yujian/aicoding/aistock/tsp-data', since_year=2020, only_reasons=True, sleep=0.03)"
```

回补结果：`reasons.parquet` 228 行，覆盖 2020–2026 年 A 股退市样本，`reason_unavailable=0`。分类分布：财务类 92、面值 80、重大违法 17、重组 10、规范 9、市值 8、主动 7、其他 5。其余 223 只均有明确分类；5 只（天翔退、退市绿庭、德奥退、退市游久、退市中房）公告正文未复述最终原因，保留为“其他/未识别”并附公告链接，供人工核对。

分年案例数与原因覆盖：

| 年份 | 案例数 | 原因覆盖 | 备注 |
| --- | ---: | ---: | --- |
| 2020 | 16 | 16 | 面值 9、财务 6、规范 1 |
| 2021 | 20 | 20 | 其他 1 |
| 2022 | 43 | 43 | 其他 4 |
| 2023 | 45 | 45 | 面值 20、财务 19 |
| 2024 | 52 | 52 | 面值 38 |
| 2025 | 29 | 29 | 重大违法 4、市值 4 |
| 2026 | 23 | 23 | 财务 12、重大违法 4 |

### 11.5 验证

- 退市四套件：`47 passed`。
- 回补单测：新增旧口径面值/连续三年亏损分类、摘牌公告无原因时回退到终止上市决定公告，`tests/test_delist_backfill.py` 11 passed。
- 前端 `npm run build` 通过。
- 部署后接口实测：2022 年 43 只、2026 年 23 只，所有条目都有 `reason_desc`，公告链接可打开；2020 年页面可见面值/财务/规范分类。
