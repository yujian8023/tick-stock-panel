# 免费股本历史源可行性验证（东方财富 股本结构接口）

日期：2026-12-02 ｜ 状态：**可用**（仅验证，未接入）

## 1. 背景

财务「股本表」当前为空：生效源扶摇无股本接口（`provider.py` 对 `table="shares"` 直接返回空表），
备用 TickFlow 为 Free 档（探活 `✗ financial(无权限)`），两边都补不了。本文验证一个免费替代源能否补齐多期股本历史。

## 2. 接口

```
GET https://datacenter-web.eastmoney.com/api/data/v1/get
  reportName=RPT_F10_EH_EQUITY
  columns=ALL
  filter=(SECURITY_CODE="600737")
  pageNumber=1&pageSize=200
  sortColumns=END_DATE&sortTypes=-1
  source=HSF10&client=PC
Headers: User-Agent: Mozilla/5.0
         Referer: https://emweb.securities.eastmoney.com/
```

- 无需 key / 无 cookie；A 股、科创板、北交所均覆盖（`920002` 实测 12 条）。
- `pageSize=200` 实测有效，绝大多数标的 1 次请求拿全历史（002121 141 条 = 1 页）。

## 3. 字段映射（→ 项目 shares 表契约）

| EM 字段 | 项目列 | 说明 |
|---|---|---|
| `END_DATE` | `period_end` | 股本变动生效日（非财报期末），date |
| `NOTICE_DATE` | `announce_date` | 公告日，实测全量非空 |
| `TOTAL_SHARES` | `total_shares` | 总股本（股） |
| `UNLIMITED_SHARES` | `float_shares` | 无限售流通股本（股） |
| `CHANGE_REASON` | （扩展列） | 变动原因，如「增发A股上市」 |

校验：`TOTAL_SHARES == UNLIMITED_SHARES + LIMITED_SHARES` 在三只抽样标的上全部成立；`END_DATE` 无重复。

## 4. 实测结果

### 4.1 覆盖（LAB 池 11 只 + 北交所 1 只）

| 标的 | 条数 | 最早 | 最新 |
|---|---|---|---|
| 000798.SZ | 30 | 1997-11-24 | 2025-03-13 |
| 000858.SZ | 42 | 1998-03-27 | 2025-12-31 |
| 002121.SZ | 141 | 2017-06-19 | 2026-09-30 |
| 002594.SZ | 40 | 2011-06-08 | 2026-06-30 |
| 300750.SZ | 85 | 2023-11-14 | 2026-09-24 |
| 301141.SZ | 8 | 2021-09-18 | 2026-10-08 |
| 510310.SH | **0** | — | — |
| 600737.SH | 22 | 1996-07-04 | 2022-04-11 |
| 600745.SH | 112 | 2023-02-16 | 2026-09-30 |
| 601318.SH | 18 | 2007-02-02 | 2025-09-03 |
| 688400.SH | 24 | 2021-06-23 | 2026-09-07 |
| 920002.BJ | 12 | 2022-12-31 | 2026-05-27 |

ETF（510310）返回空——ETF 无「股本」概念，应走本地 `etf_share/shares.parquet`（已有日频份额，510310 最新 2026-12-01 为 314.47 亿份），按需映射为 `total_shares = float_shares = shares_yi × 1e8` 并标注口径为「份额」。

### 4.2 与本地 `instruments` 当前股本一致性

11 只逐一比对 `TOTAL_SHARES/UNLIMITED_SHARES` 与 `instruments.instruments.parquet` 的 `total_shares/float_shares`：**全部完全一致**（如 600737 2,138,848,228；002121 1,672,597,008 / 1,411,302,749）。说明该源口径与现有维表同源同量纲，接入不会引入口径漂移。

### 4.3 性能与限流

- 单票 1 页：95–245 ms（含容器内 httpx 实测 245 ms）。
- 20 只连续请求无间隔：20/20 成功，3.8 s（≈5 req/s，未见限流）。
- 容器内出网正常（`docker exec` + httpx，HTTP 200）；`httpx` 已是后端依赖，无需新增包。

### 4.4 数据时效

- 最新一条通常是「最近一次股本变动」；若公司长期无变动，`END_DATE` 会停留在数年前（如 600737 停在 2022-04-11，与最新总股本一致，属正常）。
- 可直接用于历史换手率/股本分位：现有 `share_capital.apply_historical_float_shares` 正好需要 `symbol/period_end/announce_date/float_shares`。

## 5. 接入建议（如排期实施）

1. **按需懒加载**：打开个股财务页/股本 Tab 时按 symbol 拉一次，写入 `financials/shares` 缓存，TTL 7 天；不打全市场。
2. **批量只做活跃池**：LAB 11 票 + 自选 + 持仓，收盘后串行刷新（限速 ≤5 req/s），11 票约 3 秒。
3. **失败降级**：请求失败/字段缺失时保留旧缓存，回落 `instruments` 当前股本（现有 pipeline 已支持），不阻塞页面。
4. **ETF 分流**：`510xxx/159xxx` 不请求 EM，改读 `etf_share/shares.parquet`，前端标注「份额」。
5. **落库合并**：沿用 `_sync_history_table_for_symbols` 的合并写入，按 `(symbol, period_end)` 去重，不覆盖 TickFlow 存量。

## 6. 风险

- 非官方开放接口（F10 页面背后接口），无 SLA，可能改字段名或加风控；需容错与监控。
- 抓取频率过高可能触发限流/IP 封禁，务必限速并只拉需要的标的。
- 数据为「变动事件」序列，不是逐日股本；对逐日口径需 forward-fill（现有 `apply_historical_float_shares` 已是该语义）。
- 使用条款未逐条核对；仅内测自用，不对外分发原始数据。

## 7. 实施（2026-12-02，按需补齐最小闭环）

已落地「单只按需补齐」，未做全市场批量。

### 7.1 后端

`backend/app/services/share_capital_em.py`：

- `ensure_symbol_shares(data_dir, symbol, ttl_seconds=7d, force=False)`：命中缓存直接返回；否则请求东财 → 映射 → 与已有 shares 合并写入（复用 `financial_sync._merge_report_history` / `_write_table`）。
- 新增列 `change_reason` / `source`；按 `(symbol, period_end)` 去重，不覆盖 TickFlow 存量。
- 缓存元数据 `financials/shares/_em_meta.json`（symbol → 最近成功时间/条数），7 天内不重复请求。
- 失败降级：上游异常或无记录时保留旧数据，返回 `ok=false + reason`；ETF 直接返回原因，不写股本表。
- 接口 `POST /api/financials/shares/backfill?symbol=600737.SH[&force=true]`，`Depends(require_admin)`（全局数据维护仍归管理员）。

### 7.2 前端

- `api.financialSharesBackfill` + `useFinancialSharesBackfill`（成功后失效 shares/status 查询）。
- 个股财务「股本」Tab 空态：管理员显示「补齐股本历史（免费源）」按钮与来源说明；普通用户显示「暂无股本数据 · 股本历史由管理员统一维护」，不出现按钮。

### 7.3 实测

- 接口：管理员 `002121.SZ` → 200，141 条，累计 163 行；重复调用命中缓存；普通用户 → 403 `无管理员权限`；`510310.SH` → `ok=false`（ETF 不写）。
- 页面：管理员搜索 `300750.SZ` → 股本 Tab → 点补齐 → 表格出现 85 条多期记录，卡片变 248 行 / 3 只标的；普通用户 `601318.SH` → 只读提示、无按钮。
- 口径：`total_shares / float_shares` 与 `instruments` 当前值逐只一致（见 §4.2）。

### 7.4 未做/后续

1. 批量刷新（LAB 11 票 + 自选 + 持仓，收盘后串行）尚未接入管道；当前按需触发。
2. ETF 股本表仍空：份额在 `etf_share/shares.parquet`，如需在财务页展示「份额」需单独改口径与标签。
3. 非官方接口无 SLA，后续若字段变更需按 §5.3 降级逻辑兜底；建议加失败计数监控。

## 8. 扩展字段与明细表（2026-12-02）

用户反馈「股本信息太简单」，在原有总股本/流通股本基础上补充限售与变动明细。

### 8.1 后端字段

`share_capital_em._fetch_em_frame` 新增映射（schema 同步加列）：

| 字段 | 来源 | 语义 | 11 票 534 行填充率 |
|---|---|---|---|
| `listing_date` | `LISTING_DATE` | 该次变动股份的上市日（非公司 IPO 日） | 100% |
| `limited_shares` | `LIMITED_SHARES` | 限售股本 | 82% |
| `total_shares_change` | `TOTAL_SHARES_CHANGE` | 本期总股本增减（股） | 56% |
| `float_shares_change` | `UNLIMITED_SHARES_CHANGE` | 本期流通股本增减（股） | 89% |

未取股本细分类（国家股/国有法人/境内自然人/外资等）：填充率仅 1%–58%，不适合做一等列。
`listing_date` 语义已实测确认：002121 首发期 `period_end=2007-02-12`、`LISTING_DATE=2007-03-06`，即新股份上市日；300750 多数行与 `period_end` 相同，不能当作公司上市日使用。

### 8.2 存量刷新

7 天缓存会让旧标的继续缺新列，需管理员对已入库标的强制刷新一次：

```
POST /api/financials/shares/backfill?symbol=600737.SH&force=true
```

接口成功后调用 `financial_scheduler._record_sync("shares")`，`/api/financials/status` 的 `last_sync.shares` 与财务页卡片时间同步更新（此前按需补齐不会刷新该时间戳）。

### 8.3 前端

`StockFinancialDetail` 股本 Tab 改为横向明细表（仅股本 Tab）：

- 列：报告期 / 总股本 / 流通股本 / 限售股本 / 流通占比（`float/total` 现算）/ 流通变动 / 总股本变动 / 变动原因 / 公告日期。
- 数量统一显示为「亿股 / 万股 / 股」；报告期悬停显示该期「股份上市日」。
- 股本为变动事件序列，最长 141 期，只渲染最近 24 期并显示「共 N 期，显示最近 24 期」。
- 空态与补齐按钮逻辑不变（管理员可补齐，普通用户只读）。

### 8.4 实测

- 强制刷新 `600737.SH`(22) / `002121.SZ`(141) / `300750.SZ`(85)，累计 248 行 / 3 只；接口返回含 `limited_shares/total_shares_change/float_shares_change/listing_date`。
- 页面 300750：85 期、最近 24 期，2026-04-30「配售H股上市」流通变动 6238.50万股、限售 1.51亿股、流通占比 96.73%。
- 卡片「股本表」时间戳由 12/02 11:07 更新为 15:04。
- `npx tsc --noEmit` 通过；`./scripts/local_deploy.sh` 健康检查就绪。

## 9. 十大股东 / 十大流通股东（2026-12-02）

在股本明细之外补齐股东结构。数据源仍为东方财富 F10 免费接口，沿用「管理员按需补齐 + 普通用户只读」模式。

### 9.1 数据源与字段

| board | 东财 reportName | 占比口径 |
|---|---|---|
| `total` | `RPT_F10_EH_HOLDERS` | `HOLD_NUM_RATIO`，占总股本 |
| `float` | `RPT_F10_EH_FREEHOLDERS` | `FREE_HOLDNUM_RATIO`，占流通股本 |

- 单次请求 `pageSize=200` 可拿到约 20 期 × 10 名；`columns` 必须传 `ALL`，传字段子集上游返回 `result=null`。
- 落库 13 列：`symbol / board / period_end / rank / holder_name / holder_type / shares / ratio / change_text / change_ratio / market_cap / notice_date / source`。
- `change_text` 为上游文本（`不变 / 新进 / ±N股`），`change_ratio` 为变动比例，`notice_date` 仅流通股东接口提供（`NOTICE_DATE`），十大股东接口无公告日期。
- 北交所（如 `430047.BJ`）与 ETF（如 `510310.SH`）返回空：ETF 由 `is_etf_symbol` 直接拒绝并返回 `reason`。

### 9.2 后端

- `services/share_holders_em.py`：`ensure_symbol_holders(data_dir, symbol, ttl=7d, force=False)`，缓存元数据 `financials/holders/_em_meta.json`，写 `financials/holders/part.parquet`。
- 写入策略为「同一 symbol 整体替换」：两个 board 共 400 行一次落库，不复用 `_merge_report_history`（其按 `(symbol, period_end)` 合并会把 total/float 同期记录压成一份）。
- API：
  - `GET /api/financials/holders?symbol=&board=`：开放给所有登录用户；按 `period_end desc, rank asc` 返回。
  - `POST /api/financials/holders/backfill?symbol=&force=`：`require_admin`；`symbol` 必须带交易所后缀，否则 400。
- holders 未并入 `FINANCIAL_TABLES` / `_record_sync`，因此 `/api/financials/status` 不会出现未知表。

### 9.3 前端

- 个股财务新增主 Tab「十大股东」，内部按钮切换「十大股东 / 十大流通股东」。
- 表格 7 列：排名 / 股东名称 / 持股数 / 占比 / 较上期 / 类型 / 持仓市值；名称过长截断并 `title` 悬浮；数量按「亿股 / 万股 / 股」格式化。
- 默认展示最新一期 10 名，按钮「展开历史 N 期」按报告期分区展示全部期数；页头披露日期在股东 Tab 改用该期 `notice_date`，避免显示核心指标的报告披露日。
- 空态：管理员显示「补齐十大股东（免费源）」；普通用户显示「暂无股东数据 · 股东历史由管理员统一维护」，无按钮。

### 9.4 实测（2026-12-02）

- 落库 1600 行 / 4 只（300750、600737、002121、601318），每只 total/float 各 200 行；300750 十大股东 23 期、流通股东 20 期，002121 十大股东 24 期。
- 300750 最新期 2026-09-30：厦门瑞庭 10.20 亿股 / 22.04%（十大股东口径）、22.77%（流通股本口径）；香港中央结算 8.01 亿股 / 17.30%，较上期 -7376.62 万股。
- 601318 页面点「补齐十大股东」→ 20 期流通股东出现，公告 2026-10-29，首位香港中央结算(代理人) 65.10 亿股 / 35.95%。
- 普通用户 `600519.SH` 股东 Tab 显示只读提示、无补齐按钮、无 403 toast；管理员 `601318.SH` 空态按钮正常。
- `npx tsc --noEmit` 通过；前后端已部署到 beta。

### 9.5 已知限制

1. 仅管理员逐只触发，尚未接入 LAB / 自选 / 持仓批量刷新管道。
2. 十大股东接口无公告日期，股东 Tab 页头披露日期在该 board 下为空。
3. 财务页顶部摘要卡仍只有 5 张表，股东表未计入行数/标的数统计。
4. 非官方接口无 SLA；上游字段变化时按 §9.1 映射兜底并需重新探测。
