# 退市监控 P3-B：审计意见 F04、财务类合并召回与精确率抽样

> 2026-12-24。承接 [`delist-monitor-p3.1b.md`](./delist-monitor-p3.1b.md)。结论先说：**审计意见已从年报 PDF 回补到 104/104 只，原先 3 条“内控否定意见”误判已清零；F04 单独在 T-10 命中 21/27，F01/F03/F04 任一触发在 T-60 至最后交易日均为 27/28（96.4%）；当前红/橙样本抽 30 只，规则复算与严格精确率均为 100%。**

## 1. 规则编号先对齐

平台现有页面里的财务规则编号是：

| 编号 | 含义 | 是否算触发 |
| --- | --- | --- |
| F01 | 年报「亏损 + 营收不达标」 | 连续两年才终止上市 |
| F02 | TTM 同口径组合 | 只做预警，不算触发 |
| F03 | 净资产为负 | 连续两年才终止上市，单年触发 *ST |
| F04 | 财务会计报告被出具保留/无法表示/否定意见 | 触发 |
| F05 | 内控审计意见 | 预留，本版不判定 |

因此本轮审计意见统一落到 **F04**。此前 P3-1B 文档里的“F02 审计意见”是编号笔误，已同步修正；不要再把页面上的 F02（TTM）与审计意见混用。

## 2. F04 数据回补

### 2.1 来源与解析

- 东方财富 F10 `ZYZBAjaxNew` 虽返回 `OPINION_TYPE/OSOPINION_TYPE`，但值全为 `None`，不可用。
- 改用年报公告 PDF：公告列表 `np-anotice-stock.eastmoney.com/api/security/ann`，PDF `https://pdf.dfcfw.com/pdf/H2_{art_code}_1.pdf`，容器内 `pdftotext` 解析。
- 从「重要提示 / 一、审计意见」里的「……出具了……的审计报告」句提取意见类型。
- 只接受正式年报标题：`2023年年度报告`、`2023年年度报告全文`、`(更新后)`、`(修订版)`、`(二次修订版)` 等；排除摘要、英文、更正、问询、专项说明、内控、监事会、董事会、预约、披露提示、说明会、工作函、回复、修订公告、关于等。
- 每个退市样本取退市前最近 2 期已公告年报，按 `announce_date <= delist_date` 选年份。

### 2.2 分类与误判修复

分类优先级：

- `adverse`：否定意见
- `disclaimer`：无法表示意见
- `qualified`：保留意见（先排除「无保留意见」子串）
- `emphasis`：强调事项 / 持续经营重大不确定性（非标，但 F04 不触发）
- `standard`：标准无保留
- `unknown`：未识别
- `unaudited`：未经审计

关键修复：

1. 同一段里常同时出现「财务报告保留意见」和「内部控制否定意见」。最初取第一个「出具了」会抓到内控否定意见。
2. 改为收集所有候选，优先具体意见关键词，并拒绝上下文含「内部控制/内控」的候选。
3. 内控判断按句号切分，只看当前句，避免前一句「内部控制」误伤后一句「财务报告标准无保留」。
4. 候选正则用 `[^。]{0,120}?` 禁止跨句，避免把两句拼成一条。

### 2.3 回补结果

| 指标 | 结果 |
| --- | ---: |
| 样本 | 104 只 |
| 行数 | 204 行（每只最近 1–2 期） |
| 覆盖 | 104/104 只 |
| 年报年份 | 2021–2025 |
| 标准无保留 | 73 |
| 保留意见 | 55 |
| 无法表示意见 | 44 |
| 强调事项（非标不触发） | 31 |
| 否定意见 | 0 |
| 未识别 | 1 |
| 有非标意见的股票 | 71 只 |
| 抓取失败 | 4 只 |

3 条原误判已修正：

- `002502.SZ` 2023：内控否定 → 财务保留，现为 `qualified`
- `000413.SZ` 2023：内控否定 → 财务带强调事项段保留，现为 `qualified`
- `600190.SH` 2024：内控否定 → 财务无法表示意见，现为 `disclaimer`

已知缺口：

- `002280.SZ` 2023 年报第十节「审计报告正文」为空，归 `unknown`，属不可用而非误判。
- `603555.SH` 2021、`000040.SZ` 2022、`600705.SH` 2023、`600696.SH` 2025 未找到正式年报，保留为抓取失败。
- 只覆盖退市样本最近 2 期，不是全市场最新年报审计意见；页面实时 F04 仍待全市场回补。

## 3. 回测结果

回测版本 `v3`，锚点为退市前最后一个有行情的交易日，T-N 为往前第 N 个有行情交易日；停牌不补值、不推进连续计数。

| 规则 | 分母 | T-60 | T-20 | T-10 | 最后交易日 |
| --- | ---: | ---: | ---: | ---: | ---: |
| T01 面值 | 44 | 0/44 | 0/44 | 44/44（跌破） | 44/44（连续触发） |
| T02 市值 | 8 | 3/8 | 1/8 | 8/8（跌破） | 8/8（连续触发） |
| F01 亏损+营收 | 28 | 15/28 | 15/28 | 8/28 | 8/28 |
| F03 净资产为负 | 28 | 6/28 | 6/28 | 3/28 | 3/28 |
| F04 审计意见 | 28 | 11/28 | 11/28 | 21/27 | 21/27 |
| **F01/F03/F04 任一** | **28** | **27/28** | **27/28** | **27/28** | **27/28** |

解释：

- F04 从 T-60 的 11/28 升到 T-10 的 21/27，是因为 4 月底年报披露后，锚点前最近年报从旧年度切到新年度；报告期切换是 point-in-time 正确行为，不是回放错误。
- 财务类合并召回 96.4%，唯一漏判是 `603133.SH`：2023 年营收 1.445 亿元（高于 1 亿元线）、净利润 -0.667 亿元、每股净资产 1.03 元、审计意见为强调事项段无保留，四条规则都不触发。它的实际退市口径很可能用了「扣除后营业收入」，当前利润表只有总营业收入，没有扣除后口径，这是下一轮最大缺口。
- F01 单规则 T-10 只有 8/28，主要是营收略高于红线、利润靠非经常性损益转正、以及扣除后营收缺失。

## 4. 精确率抽样与阈值校准

### 4.1 抽样方法

- 数据：`data/delist/snapshot.parquet`，`as_of=2026-12-23`。
- 池：红色 `triggered` + 橙色 `high`，共 95 只（4 + 91）。
- 分层：全部红色 4 只 + 全部「高危但无规则命中」样本 + 固定种子 `20261224` 随机补足到 30 只。
- 复算：从快照字段独立重算 T01/T02/F01/F02(TTM)/F03，和 `rule_hits` 比对；严格口径要求至少命中一条规则或已进入最后 5 个交易日。

### 4.2 校准前后

校准前，`high` 有一个漏洞：只要价格或市值距离红线小于 5%，即使连续计数为 0，也直接给橙色。实际出现 5 只收盘价刚好 1.00–1.04 元、没有任何规则命中的股票被标成高危，属于「临界」而不是「已触及」。

校准后：

- `high` 的近距离条件增加「已有跌破计数」或「剩余天数 ≤5」。
- 纯贴近红线、从未跌破的，降为 `watch`。
- 结果：`triggered/high/watch/observe/none = 4/91/55/19/5418`，高危池从 96 降到 91。

### 4.3 抽样结果

| 指标 | 结果 |
| --- | ---: |
| 抽样 | 30 只 |
| 规则复算一致 | 30/30（100%） |
| 严格精确率（有规则命中或剩余 ≤5 日） | 30/30（100%） |
| 含临界口径 | 30/30（100%） |

产物：

- `data/delist/precision.json`
- `data/delist/precision_sample.csv`

注意：这里的「精确率」是规则计算正确且确实触及/临界，不是「未来一年一定退市」。后者需要等真实退市事件，当前无法提前得到。

## 5. 代码与运行

新增/修改：

- `backend/app/services/delist_audit.py`：F04 审计意见回补，含多候选、按句排除内控、段落回退、严格年报标题。
- `scripts/delist_audit.py`：回补 CLI。
- `backend/tests/test_delist_audit.py`：审计分类、标题选择、PDF 来源、缺表读取。
- `backend/app/services/delist_backtest.py`：
  - `BACKTEST_VERSION="v3"`。
  - F04 接入 `_financial_snapshot`，保留 `audit_available/audit_opinion/audit_label`。
  - 新增 `F_ALL` 财务合并召回。
- `backend/app/services/delist_monitor.py`：高危「贴近红线」条件校准，纯临界降为 watch。
- `scripts/delist_precision.py`：红/橙样本分层抽样与复算。
- `backend/tests/test_delist_backtest.py`、`test_delist_monitor.py`：新增 F04、F_ALL、临界降级测试。

运行：

```bash
# 审计意见回补
docker cp scripts/delist_audit.py tsp:/tmp/delist_audit.py
docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_audit.py --sleep 0.05

# 回测
docker cp scripts/delist_backtest.py tsp:/tmp/delist_backtest.py
docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_backtest.py --since-year 2024

# 精确率抽样
docker cp scripts/delist_precision.py tsp:/tmp/delist_precision.py
docker exec -w /app tsp /app/.venv/bin/python /tmp/delist_precision.py
```

## 6. 验证

```bash
docker cp backend/tests/test_delist_monitor.py tsp:/tmp/test_delist_monitor.py
docker cp backend/tests/test_delist_backtest.py tsp:/tmp/test_delist_backtest.py
docker cp backend/tests/test_delist_audit.py tsp:/tmp/test_delist_audit.py
docker exec -w /app tsp sh -lc 'cd /app && uv run --with pytest python -m pytest /tmp/test_delist_monitor.py /tmp/test_delist_backtest.py /tmp/test_delist_audit.py -q'
# 34 passed
```

## 7. 仍未完成

1. **扣除后营业收入**：当前利润表只有总营收，F01 会放过「总营收过线、扣除后不达标」的样本（如 `603133.SH`）。需要从年报「营业收入扣除情况表」或 F10 专项字段补。
2. **全市场审计意见**：现只覆盖 104 只退市样本最近 2 期，页面实时 F04 还未接入全市场最新年报。
3. **审计意见覆盖年限**：是否从最近 2 期扩到 9 期，待定；扩年限会显著增加 PDF 抓取量。
4. **T02 股本生效日**：仍用 `END_DATE`，未改用公告日/变动公告日做更严格 point-in-time。
5. **精确率的真实标签**：当前是规则正确性抽样，不是未来退市结果；需要 2027 年真实退市样本做 out-of-sample 验证。
