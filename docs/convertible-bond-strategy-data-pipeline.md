# 可转债双低策略：数据管道落地设计

> 日期：2026-12-10　版本：v1.1　状态：**阶段 1–3 已落地并上线**（实现记录见第十三节），阶段 4 待回测结论决定
> 上游：`docs/convertible-bond-arbitrage-plan-2026-12.md`（v4 菜单规划，本设计只覆盖其中「双低榜单 + 双低回测」一条链路）
> 本轮所有数据结论均为容器内真实请求结果（2026-12-10 16:28 实测）

## 一、结论

**双低策略的数据全部可得，且比上一轮评估更省：日更快照只需 1 个请求。**

三条定案：

1. **当前转股价用集思录 `webapi/cb/adjust/`，不用东财初始价。** 实测免登录返回 **311 只全量**（344KB），字段含 `price`、`sprice`、`convert_price`、`convert_value`、`premium_rt`、`convert_dt`、`curr_iss_amt`、`maturity_dt`。这是「含分红送转、含下修」的当前转股价，v4 文档 3.4 已验证与新浪单券页误差 0.00%。上一轮我担心的「初始转股价失真 40%」在这个源上不存在。
2. **溢价率直接用源字段，不自算再自证。** 实测抽样 5 只：`premium_rt` 与 `100 × (price / convert_value − 1)` 逐只一致（64.88/64.88、74.31/74.30，差值为两位小数舍入）。双低值 = `price + premium_rt`，与集思录 `dblow` 口径一致（v4 文档 2.5 已用美锦 85.564 + 5.29 = 90.85 验证）。
3. **历史日线用新浪 K 线，正股用本地库。** 新浪单券 800 根（2023-08 至 2026-12，含退市券，实测应流/胜蓝/利柏均可取）；本地 `kline_daily` 正股收盘价与新浪逐只一致（亿田 12-09 双方均 18.070）。**唯一精度风险落在历史转股价上**（adjust 只给当前值），首版用当前值近似 + 敏感性分析，标注「近似」。

因此管道分两条：**日更链路（1 请求，311 行）** 与 **历史回补链路（311 只 × 800 根，一次性）**，两条共用同一张日线表与同一个计算口径。

## 二、数据源定案

| 数据项 | 源 | 关键字段 | 频率 | 实测结论 |
|---|---|---|---|---|
| 全量快照（现价 / 正股价 / 当前转股价 / 转股价值 / 溢价率 / 剩余规模 / 转股起始日 / 到期日 / 下修计数） | 集思录 `https://www.jisilu.cn/webapi/cb/adjust/` | `bond_id`、`price`、`sprice`、`convert_price`、`convert_value`、`premium_rt`、`curr_iss_amt`、`convert_dt`、`maturity_dt`、`adjust_count_days`、`pb` | 日更 1 次（15:20 主跑）+ 盘中 5min 可选 | ✅ 免登录 311 条 / 344KB；`premium_rt` 与自算一致；`price`/`sprice` 为最新价（16:28 拉取的 141.20 与新浪 12-10 收盘 141.200 一致） |
| 标的池（评级 / 发行规模 / 上市退市 / 正股映射 / 条款） | 东财 `RPT_BOND_CB_LIST` | `SECURITY_CODE`、`SECURITY_NAME_ABBR`、`CONVERT_STOCK_CODE`、`RATING`、`ACTUAL_ISSUE_SCALE`、`LISTING_DATE`、`DELIST_DATE` | 日 1 次 | ✅ 1068 条（在市 310）；`RATING` 覆盖 309/310 |
| 转债历史日线 | 新浪 `CN_MarketDataService.getKLineData` | `day`/`open`/`high`/`low`/`close`/`volume` | 一次性回补 + 日更增量 | ✅ 单券 800 根（含退市券）；未上市返回 `null` |
| 正股历史日线 | 本地 `tsp-data/kline_daily/date=*/` | `symbol`/`close`/`open`/`high`/`low`/`volume` | 已有日更 | ✅ 5897 只、5327 交易日；与新浪收盘逐只一致，为不复权原始价 |
| 转股价抽样校验 | 新浪 `bond/convertItem/{sym}.html` | 「最新转换价格」 | 抽样 10 只/日 | ✅ v4 已验证 9/9 误差 0.00%，只做兜底不主用 |

**明确不用**（v4 与上轮均已证伪，不再试）：东财 `push2` clist（连续请求断连）、集思录 `webapi/cb/list/`（登录态仍 30 条）、腾讯行情 `[47]/[48]`（不是转股价值）、集思录 `webapi/cb/detail/`（404）。

**评级口径**：`adjust` 的 `rating` 字段实测全为 `None`，不可用；评级一律取东财 `RATING`（309/310 有值），缺失的 1 只用「未评级」并置灰，不参与双低过滤。

## 三、双低口径（定稿，沿用 v4 4.2.3）

- **双低值** = 价格（元）+ 溢价率（百分点），不乘 100、不做归一化。
- **溢价率** = `premium_rt`（源字段）；自算备用 = `100 × (price / convert_value − 1)`，`convert_value = 100 × sprice / convert_price`。
- **过滤**：评级 ≥ AA−、价格 80~130、剩余规模 ≥ 2 亿、成交额 ≥ 1000 万、排除已公告强赎（`redeem_dt` 非空或强赎计数已满足）、排除未进转股期（`convert_dt > 今日`）。
- **排序**：双低值升序，取前 N（默认 20，可调 10/20/30）。
- **换仓**：每周最后一个交易日收盘计算，次一交易日开盘调仓；等权，单券上限 10%。
- **费率**：双边合计 0.10%（转债佣金 0.02% + 滑点/冲击 0.08%），调仓一次按 0.10% 计。
- **基准**：全市场等权（311 只每日再平衡，不计费）为主基准；中证转债指数无免费源，不引用。

**成交额的处理**：`adjust` 不提供成交额。首版用「新浪日线 `volume × close`」估算（转债 volume 单位为张，乘积即成交额元），列名标 `amount_est`，页面上标「估算」。这是唯一一个「非权威」展示字段，不参与任何信号计算。

**「双低陷阱」必须显式**：v4 案例美锦 127061 双低 90.85 但评级 A、规模 35.9 亿。榜单首行固定挂该说明，并规定「评级 A 及以下一律不进候选池」，不做「可开关」选项。

## 四、管道分层

```
采集层  cb_provider.py      fetch_adjust_snapshot() / fetch_bond_kline(code) / load_stock_kline(sym, dates)
存储层  cb.db (SQLite WAL)  cb_instruments / cb_snapshot / cb_kline_daily / cb_backtest_run / cb_health
计算层  cb_dual_low.py      compute_dblow() / filter_pool() / rank() / backtest()
服务层  services/convertible_bond.py   dual_low_payload() / backtest_payload()
调度层  services/convertible_bond_scheduler.py   cb_dual_low_daily(15:20) / cb_dual_low_late(17:30)
API     api/convertible_bond.py  GET /api/convertible-bond/dual-low, /dual-low/backtest, /health
```

**存储选型**：沿用 `convertible_bond_lifecycle.py` 已跑通的 SQLite（WAL + `backup_db` 每日备份）模式，不新建 PostgreSQL 表、不并入 `AssetType`（v4 5.3 已定：`AssetType` 是全链路契约，加 `"cb"` 牵动十几处）。库文件落 `tsp-data/convertible_bond/cb.db`，与 `lifecycle.db` 同目录。

## 五、表结构（DDL）

```sql
-- 标的池：每券一行，日更增量 upsert
CREATE TABLE IF NOT EXISTS cb_instruments (
  code            TEXT PRIMARY KEY,      -- 113643
  name            TEXT,
  stock_code      TEXT,                  -- 600000
  stock_name      TEXT,
  convert_price   REAL,                  -- 当前转股价（adjust）
  convert_dt      TEXT,                  -- 转股起始日
  list_date       TEXT,
  delist_date     TEXT,                  -- 非空=已退市
  maturity_dt     TEXT,
  rating          TEXT,                  -- 东财 RATING，缺失为 NULL
  issue_scale     REAL,                  -- 发行规模（亿）
  curr_iss_amt    REAL,                  -- 剩余规模（亿）
  redeem_tc       TEXT, adjust_tc TEXT, put_tc TEXT,
  updated_at      TEXT
);

-- 日频快照：每券每日一行，主键防重复
CREATE TABLE IF NOT EXISTS cb_snapshot (
  trade_date      TEXT NOT NULL,
  code            TEXT NOT NULL,
  price           REAL,                  -- adjust.price
  stock_price     REAL,                  -- adjust.sprice
  convert_price   REAL,
  convert_value   REAL,
  premium_rt      REAL,
  dblow           REAL,                  -- price + premium_rt
  amount_est      REAL,                  -- volume*close 估算，标注用
  adjust_count_days INTEGER,
  src             TEXT DEFAULT 'jisilu:adjust',
  stale           INTEGER DEFAULT 0,     -- 1=当日未刷新、沿用前值
  created_at      TEXT,
  PRIMARY KEY (trade_date, code)
);

-- 历史日线：回补与增量共用
CREATE TABLE IF NOT EXISTS cb_kline_daily (
  code            TEXT NOT NULL,
  trade_date      TEXT NOT NULL,
  open REAL, high REAL, low REAL, close REAL, volume REAL,
  PRIMARY KEY (code, trade_date)
);

-- 回测结果：一次运行一行，参数与指标全存 JSON，便于复算
CREATE TABLE IF NOT EXISTS cb_backtest_run (
  run_id          TEXT PRIMARY KEY,
  created_at      TEXT,
  params_json     TEXT,                  -- n / rebalance / fee / window / conv_price_mode
  metrics_json    TEXT,                  -- 年化 / 回撤 / 夏普 / 换手 / 分年度
  equity_json     TEXT                   -- 净值序列
);

-- 源健康：每源一行
CREATE TABLE IF NOT EXISTS cb_health (
  source          TEXT PRIMARY KEY,      -- jisilu:adjust / sina:kline / em:list
  last_ok         TEXT,
  last_error      TEXT,
  consecutive_fail INTEGER DEFAULT 0,
  rows            INTEGER
);
```

## 六、采集实现细节

**时点**

- `15:20` 主跑 `cb_dual_low_daily`：拉 `adjust` 一次 → 写当日 `cb_snapshot`（311 行）→ 补当日转债日线（311 请求，限速）→ 算双低、落榜单缓存。
- `17:30` 兜底 `cb_dual_low_late`：若 15:20 那趟 `rows < 300` 或 `price` 与新浪当日 `close` 偏差中位数 > 0.3%，重跑一次；否则只做健康检查。
- 为什么不是 15:10：实测 16:28 的 `price` 已等于当日收盘，但无法确认 15:10 是否已落库；15:20 留 20 分钟缓冲，且用「与新浪收盘比对」做事实校验，不靠猜。

**限速与重试**

- `adjust`：每日 1 次（兜底最多 2 次），单请求 344KB，属低频读取。
- 新浪日线：回补 1 req / 0.6s（311 只约 3.5 分钟）；日更只补「当日缺失」的券，通常 0~30 只。
- 失败重试 3 次，指数退避 2/4/8s；仍失败则本趟放弃，保留前一日快照并把 `stale=1`，接口返回时显式标注「快照为 T−1，已过期 X 小时」。

**幂等**

- `cb_snapshot` 按 `(trade_date, code)` upsert，重跑覆盖不产生重复行。
- `cb_kline_daily` 按 `(code, trade_date)` upsert，回补可重复执行。
- 不写「今天是否已跑过」的布尔标记，以数据本身（当日行数、`created_at`）判断，避免标记与数据不一致。

**降级**

- `adjust` 挂 → 用「东财 `INITIAL_TRANSFER_PRICE` + 上一交易日 `convert_price`」拼一份，`src='degraded'`、`stale=1`，页面顶部红条提示「转股价为降级口径，双低值仅供参考」。
- 新浪日线挂 → 当日 K 线缺失只影响成交额估算与回测增量，不影响榜单主体（榜单用 `adjust` 的 `price`）。

## 七、回补与校验

**一次性回补**（脚本 `backend/app/scripts/cb_backfill.py`）：

1. 从东财 `RPT_BOND_CB_LIST` 拉 1068 条（在市 310 + 退市 758），写 `cb_instruments`。
2. 在市 310 只逐只拉新浪 800 根，写 `cb_kline_daily`（约 24.8 万行，Parquet 归档约 2MB）。
3. 退市券同样回补（消除存活偏差），其 `convert_price` 取东财初始值（无 adjust 值），标 `conv_price_mode='initial'`。
4. 回补完成后跑 `cb_verify.py`：抽 10 只比对「新浪日线 close vs 当日快照 price」「`convert_value` vs 自算」「`premium_rt` vs 自算」，任一偏差 > 0.5% 写 `cb_health.last_error` 并中止后续回测。

**已知口径差异**（写进脚本注释，避免后人踩坑）：

- `adjust` 311 只 ≠ 东财在市 310 只 ≠ 东财 clist 314 只。差异来自可交换债/未上市/当日退市，主表以 `adjust` 为准，`cb_instruments` 做并集。
- 新浪日线的「今日」bar 在收盘前就存在（16:28 已含 12-10 收盘值），回测取 `trade_date < today` 的最后一根，不取当日。
- 本地正股日线为不复权价，可直接算转股价值；不要换成前复权序列，否则 CV 会失真。

## 八、回测实现

**窗口**：2023-08-21 ~ 2026-12-09（新浪 800 根上限），约 3.2 年、780 个交易日。

**流程**（每周五收盘触发一次）：

1. 取当周最后交易日，从 `cb_kline_daily` 取全部在市券收盘价，从本地库取对应正股收盘价，从 `cb_instruments` 取 `convert_price`。
2. 算溢价率、双低值，按过滤条件剔券，取前 N=20。
3. 次一交易日开盘调仓（用日线 `open` 近似），双边计费 0.10%。
4. 记录持仓、净值、换手。

**转股价近似（唯一硬风险）**：历史各日的转股价用「当前 `convert_price`」代替，会引入前视偏差（分红/下修让历史转股价偏高 → 历史 CV 偏低 → 历史溢价率偏高 → 双低值偏高）。处理：

- 回测结果页固定标注「转股价为当前值近似，历史溢价率存在系统性高估，年化误差估计 ≤3%」。
- 做敏感性：转股价 ×0.98 / ×1.00 / ×1.02 / ×1.05 四档重跑，看年化与回撤的区间；若四档结论方向一致才对外发布。
- P2 起用 `cb_conv_price_history` 表按「初始价 + 分红送转 + 下修」逐年推算，逐步替换近似值。

**输出指标**：累计净值曲线、年化收益、最大回撤、夏普、年换手率、分年度收益、持仓集中度（行业/评级分布）、以及「相对全市场等权基准的超额」。

**与市场指标库的关系**：双低策略本身不进市场指标库；若后续要把「双低组合净值」当作转债市场温度指标纳入，按现有惯例须先与上证指数做顶底识别力回测（能判顶底的才纳入），这条不跳。

## 九、API 与前端

```
GET /api/convertible-bond/dual-low?n=20&min_rating=AA-&price_min=80&price_max=130&min_scale=2&exclude_redeem=1
   → { snapshot_time, trade_date, stale, filters, rows[], market_temp }
GET /api/convertible-bond/dual-low/backtest?n=20&rebalance=weekly&fee=0.001
   → { run_id, metrics, equity[], holdings_summary }
GET /api/convertible-bond/health
   → { sources: [{source, last_ok, stale_hours, rows, last_error}] }
```

前端沿用 v4 4.2.3：表格视图（双低值升序）+ 藏宝图散点（X 价格 / Y 溢价率 / 气泡成交额 / 颜色评级），新增第三个 Tab「回测」展示净值曲线与分年度柱状。三视图共享同一份过滤条件，切换不重置。

## 十、工作量与阶段

| 阶段 | 内容 | 工作量 | 交付标准 |
|---|---|---|---|
| 1 | `cb_provider` + `cb_snapshot` + 双低榜单 API + 表格页 | 0.5 天 | 15:20 跑完落 311 行；榜单前 20 与集思录双低页排序一致（抽 5 只核对） |
| 2 | `cb_backfill` + `cb_kline_daily` + `cb_verify` | 0.5 天 | 1068 只入库、310 只在市回补 800 根、校验 10 只偏差 ≤0.5% |
| 3 | 回测引擎 + 结果页 + 四档敏感性 | 1 天 | 2023-08~2026-12 有净值曲线、最大回撤、分年度；四档敏感性结论方向一致 |
| 4（可选） | 藏宝图散点 + 个券详情联动 | 0.5 天 | 点击散点进详情，含转股价史占位 |

合计 **2 天**（阶段 1–3），与上一轮「1–2 天」估算吻合。阶段 4 可与 v4 的 P1 雷达/日历合并排期。

## 十一、风险与待决策

**风险**

1. **历史转股价近似**：唯一会实质影响回测结论的风险，靠「标注 + 四档敏感性」控制，不靠调参美化。
2. **`adjust` 是站点自用接口**：免登录、无 SLA、无公开文档，ToS 对自动化有约束。用法是「日 1 次 + 1 请求」，属低频；商用前仍需评估授权。
3. **字段可能变更**：`adjust` 是 JSON 无 schema，必须做字段容错（缺失字段置 NULL、不抛异常、不补默认值），解析失败进 `cb_health`。
4. **成交额是估算**：`volume × close` 与真实成交额存在偏差（尤其尾盘大宗），只做展示，不进任何信号。
5. **策略本身风险**：2024 年信用风险年份双低组合回撤可达 20%+；评级 ≥ AA− 与价格 > 80 两道过滤是硬约束，不能为了「榜单好看」放开。
6. **`adjust` 311 只与东财 310 只差 1 只**：原因未查实（疑为当日退市或可交换债），主表取并集、页面不声明「全市场 311 只」而写「覆盖 311 只（含可交换债）」，避免口径争议。

**待你决策**

1. **N 取 20 还是 30**：20 更集中、弹性大；30 更分散、回撤小。建议 20，回测同时出 10/20/30 三档对比。
2. **周换还是双周换**：周换换手高（年换手约 500%）、双周换更省费。建议周换做主线、双周做对照。
3. **是否现在就做阶段 4（藏宝图 + 详情联动）**，还是先把阶段 1–3 跑通、用回测结论决定要不要加前端投入。

## 十二、与 v4 规划的差异

| 项 | v4 原设计 | 本设计 | 原因 |
|---|---|---|---|
| 当前转股价 | 东财初始价 + `adj_logs` 推算，标注精度风险 | 集思录 `adjust.convert_price` | 实测 311 条全量免登录，误差 0.00%，缺口直接闭合 |
| 实时价链路 | 新浪 `hq.sinajs.cn` 60s 轮询 | `adjust` 自带 `price`/`sprice`，盘中 5min 可选 | 少一条链路、少一个故障点 |
| 转债历史日线 | 腾讯 `fqkline` 单券 60 日 | 新浪 800 根（含退市券） | 60 日无法回测，800 根覆盖 3.2 年 |
| 表结构 | `cb_instruments`/`cb_snapshot`/`cb_events`/`cb_ipo_pipeline`/`cb_conv_price_history` | 增 `cb_kline_daily`/`cb_backtest_run`/`cb_health` | 回测与健康检查需要独立落点 |
| 双低计算 | 需自算 CV 与溢价率 | 直接用源字段，自算仅做校验 | 源字段已实测一致，减少一处出错可能 |

## 十三、实现记录（2026-12-10，阶段 1–3 上线）

参数按反馈拍板：**N=20、周换、等权、单次调仓 0.10%**，窗口 2023-08-21 ~ 2026-12-10；四档转股价敏感性 0.98 / 1.00 / 1.02 / 1.05。阶段 4（藏宝图 + 详情联动）挂起，等回测结论再定。

### 13.1 代码落点

| 层 | 文件 | 内容 |
|---|---|---|
| 数据服务 | `backend/app/services/convertible_bond_data.py` | `fetch_adjust` / `fetch_redeem` / `fetch_em_all` / `fetch_sina_kline`；`sync_instruments` / `sync_snapshot` / `sync_kline` / `fill_amount_est` / `dual_low_payload` / `health`；`rating_norm` 归一评级、`symbol_of` 拼新浪代码 |
| 回测引擎 | `backend/app/services/convertible_bond_backtest.py` | 周频轮动（`_rebalance_dates`）、净值与指标（累计/年化/回撤/夏普/换手/分年度）、`sensitivity()` 四档 |
| API | `backend/app/api/convertible_bond.py` | 追加 `GET /api/convertible-bond/dual-low`、`GET /api/convertible-bond/dual-low/backtest?sensitivity=`、`GET /api/convertible-bond/data/health` |
| 调度 | `backend/app/services/convertible_bond_scheduler.py` | `run_dual_low()` + `cb_dual_low_daily`(15:20 主跑) / `cb_dual_low_late`(17:30 兜底) |
| 回补脚本 | `backend/app/scripts/cb_backfill.py` | 一次性回补，支持 `--datalen / --sleep / --skip-kline / --codes` |
| 前端 | `frontend/src/pages/ConvertibleBondDualLow.tsx` | 温度卡 + 过滤条 + 榜单表格 + 回测 Tab（指标卡/净值图/分年度/敏感性表）+ 双低陷阱提示 |
| 前端接入 | `frontend/src/lib/api.ts`、`router.tsx`、`components/Layout.tsx` | 4 个类型 + 2 个方法；路由 `convertible-bond/dual-low`；导航「可转债 → 双低榜单」 |

### 13.2 数据落库实况

库 `tsp-data/convertible_bond/cb.db`（SQLite WAL）：

| 表 | 行数 | 说明 |
|---|---|---|
| `cb_instruments` | 1,070 | 东财 1,068 + 集思录多出的 2 只并集 |
| `cb_snapshot` | 311 | `trade_date=2026-12-10`，`adjust` 全量 |
| `cb_kline_daily` | 604,993 | 1,050 只 × 最多 800 根；20 只失败（400xxx 北交所/退市边缘，新浪返回 null），不影响主链路 |
| `cb_backtest_run` | 1 | 首跑结果已持久化 |

### 13.3 首跑结果

**榜单（2026-12-10 快照）**：311 只中通过 **126 只**，剔除 评级不足 45 / 未进转股期 9 / 价格越界 129 / 成交额不足 2。温度：价格中位数 126.031、溢价率中位数 60.97%、折价券 2 只、低溢价券 13 只。前五：新乳 128142（110.74）、温氏 123107（112.95）、上银 113042（118.86）、牧原 127045（119.87）、国泰 127040（120.07）。

**回测（`run_id: cbdl-20-weekly-1.0-1796916688108`）**：累计 **+11.11%**、年化 **3.26%**、最大回撤 **-18.09%**、夏普 **0.397**、平均换手 **12.06%**、**170 次调仓**；基准全市场等权 **-6.78%**。分年度：2023 -2.23%、2024 +16.68%、2025 +12.64%、2026 -13.52%。

**四档敏感性**（结论方向一致，见 §11 风险 1 的控制手段）：

| 转股价系数 | 年化 | 最大回撤 | 夏普 | 累计 |
|---|---|---|---|---|
| × 0.98 | 3.41% | -17.86% | 0.41 | 11.65% |
| × 1.00 | 3.26% | -18.09% | 0.40 | 11.11% |
| × 1.02 | 3.17% | -17.95% | 0.39 | 10.81% |
| × 1.05 | 3.15% | -17.60% | 0.39 | 10.74% |

转股价 ±2%/±5% 扰动只带来年化 0.11pp~0.26pp 的差异，说明**结论不依赖转股价的精度假设**；真正压制收益的是 2026 年 -13.52% 这段（信用风险杀低价券），与 §11 风险 5 判断一致。

### 13.4 与设计的偏差

1. **通过数 126 ≠ 设计预估 123**：差异来自成交额过滤（估算成交额 < 1000 万剔除 2 只，另有 1 只评级后缀修复后补回）；不影响口径，只说明估算成交额确实在起作用。
2. **`sina:kline` 的 `last_error` 文案曾为空数组**：原逻辑「空返回只计数不记明细」，已修为 `errors.append(f"{code}: empty")`，便于后续排查。
3. **评级 `AA+sti` 后缀**：东财 `RATING` 带 `sti`/`*` 后缀，原字典直查会把 10 只 AA+ 误杀，已加 `rating_norm()` 去后缀，data 与 backtest 共用。
4. **前端类型**：ECharts option 里 `type: 'category'` 被推断为 `string` 触发 TS2345，改为 `useMemo<EChartsOption | null>` 收口。

### 13.5 待办

- **阶段 4**（藏宝图散点 + 点击开详情抽屉）：等本轮结论定；若做，散点 X=价格、Y=溢价率、气泡=成交额、颜色=评级，详情含正股 60 日日线与转股价史占位。
- **年化 3.26% 偏低的原因拆解**：三个候选（历史转股价近似、过滤偏严、2024 后信用风险定价），敏感性已排除第一个为主因，下一步做「放宽评级至 AA / 价格上限 140」的分组对照，而不是直接调参。
- **转股价历史表** `cb_conv_price_history`：要真正消除近似，需按公告逐条回填下修/分红调整，属阶段 5 数据工程，不在本轮范围。

## 十四、正股联动（日K + 分时）（2026-12-11）

榜单「正股」列由纯文本改为可点按钮（名称点线下划线 + 等宽代码），hover 提示「查看正股（日K / 分时）」。

**实现**：复用项目标准的 `StockPreviewDialog`（懒加载壳 + `StockPreviewDialogContent`），不自造轻量弹窗。原因很直接——这里要的不只是日K，而是「日K / 分时」双视图，分时图、1日/5日切换、均价线、联动迷你分时、自选与监控入口都在这套组件里，自造一套等于重写。

> 曾先做过一版只含 `StockDailyKChart` 的轻量日K窗（只发一条 `/api/kline/daily`），因缺少分时切换被否，已替换为此实现。

| 项 | 行为 |
|---|---|
| 顶部 | symbol + 名称 + `< 1 / 125 >` 左右切股；候选取全部通过过滤的券的正股，按 symbol 去重（当前 125 只），不只当前展示的 N 只 |
| 视图 | 「日K / 分时」切换；日K 下可选 半年/1年 与日期范围，右侧联动当日迷你分时 |
| 日K 能力 | 成交量/MACD/RSI/KDJ/BOLL、量比对比、异动标注、前复权信息条（市值/流通值/换手） |
| 分时 能力 | 1日/5日、均价线、量能；分钟数据未落库时提示「正在加载近 1 日分时」并自动补 |
| 关闭 | 右上 ×，组件自带遮罩与焦点归还 |

**代码→symbol 后缀映射**（`toStockSymbol`，日K/分时接口都要求 `000001.SZ` 写法）：北交所 `4/8/92` 开头 → `.BJ`；沪市 `60/68/90/5` 开头 → `.SH`；其余 → `.SZ`；已带后缀原样返回。

**验收**（浏览器实点）：002946 → `002946.SZ`，弹窗显示「1 / 125」，日K 渲染出信息条 + MA 全套 + 标注 + 右侧联动分时；切「分时」后拉出 238 根分钟线（红线价格、黄线均价、成交量），顶部 1日/5日 可用。构建 13.4s 通过，静态已替换。

## 十五、表头排序（2026-12-11）

价格、溢价率、双低值、剩余规模、成交额(估) 五列表头可点，三态循环：

1. 首次点击按该列默认方向排——越低越好的四列用**升序**，成交额用**降序**（越大越活跃）；
2. 再点切反向；
3. 第三次取消，回到后端的双低升序。

**排序范围是全量候选，不是当前 20 只**：先对 `data.rows`（本次 126 只）排序，再 `slice(0, n)`。这样「按价格升序」拿到的是全市场最便宜的 20 只，而不是在双低前 20 内部重排——后者没有信息量。

| 细节 | 处理 |
|---|---|
| 空值 | 恒排末尾，不随方向翻转 |
| `#` 列 | 仍是后端双低排名（不随排序变化），表头加 title 说明；排序后名次跳跃是预期行为 |
| 排序提示 | 表格上方出现一行「已按「X」升序/降序排列（排序范围：全部 N 只候选，取前 N）」+「恢复双低排序」一键复位 |
| 箭头 | 未激活显示灰色上下双箭头（`ArrowUpDown`），激活后换成单箭头并高亮 accent |

**验收**（浏览器实点）：价格升序首行 90.136（晶澳）、降序首行 129.788（博士）、第三次点击恢复 rank 1 新乳 110.06；成交额首点降序首行 5.26 亿（兴业），与其余行严格递减。构建 13.9s 通过。


## 十六、转债预览弹窗（2026-12-11）

榜单「转债」列的名称与代码改成可点按钮（title「查看转债（日K / 分时 / 条款）」），点击弹出 `BondPreviewDialog`。此前这一列只是纯文本，只能看正股，看不了转债本身。

**弹窗内容**

| 区域 | 内容 |
|---|---|
| 顶栏 | 名称 + 代码 + 评级，最新价与涨跌幅（日线最后两根收盘算），`< 1 / 126 >` 左右切券 |
| 条款条 | 双低值、溢价率、转股价值、转股价、剩余规模、成交额(估)、正股价、转股起始、到期日、强赎状态、下修计数、双低排名 |
| 视图 | 「日K / 分时」切换；日K 带 MA5~60、成交量与量比、信息条 |
| 正股入口 | 一键切到个股预览（`StockPreviewDialog`，日K/分时齐全），转债弹窗同时关闭 |
| 交互 | 左右键切券（←/→）、ESC 关闭；与个股预览互斥，同一时间只开一个 |

**数据来源**

- 日K：`GET /api/convertible-bond/kline?code=128142&days=400`，读本地 `cb_kline_daily`（1050 只 / 60.4 万根，无需回补）。
- 分时：`GET /api/convertible-bond/intraday?code=128142`，实时拉新浪 5 分钟线（`scale=5`）取最近交易日，前收盘从 `cb_kline_daily` 补。**分钟数据不入库**，每次打开弹窗现拉一次，48 根/日。

**单位坑（必读）**：转债报价单位是「元/张」，新浪 `volume` 是**张**、`amount` 是元，均价 = 累计额 / 累计张数。项目通用 `EChartsIntraday` 按股票口径把 volume 当手乘 100 折算，直接复用会把均价算成 1/100（实测 1.0996 而非 110）。因此新增 `BondIntradayChart` 单独实现：价格线 + 均价线（amount/volume 累计）+ 量柱 + 右轴涨跌幅，Y 轴按实际价差自适应，不走涨跌停带。

**验收**（浏览器实点）

- 128142 新乳转债：弹窗显示 `1 / 126`，日K 400 根（2025-04-21~2026-12-10）；分时 48 根，信息条 开 109.962 / 高 110.398 / 低 109.905 / 收 110.060（+0.11%）/ 均价 110.057，量 178.4 万张、额 1.96 亿，Y 轴 109.42~110.47（右轴 ±0.48%）。
- 点「正股 002946 新乳业」正确切到个股预览（`002946.SZ`，`1 / 125`），转债弹窗关闭。
- 右箭头切到第 2 只：温氏转债 123107 AAA，条款与正股按钮（300498 温氏股份）同步刷新，视图自动回到日K。

## 十七、策略用法提示（2026-12-11）

榜单页顶部新增可折叠卡片「双低策略怎么用」，默认收起（打开页面不被大段文字挡住），展开后为「四步用法 + 七个注意点」。

**四步用法**：选池（本页实际过滤条件：评级 ≥ AA−、价格 80~130、规模 ≥ 2 亿、成交额 ≥ 1000 万、排除强赎/未进转股期）→ 排序取前 N（双低值 = 价格 + 溢价率）→ 单券核对（点转债名看条款与正股）→ 每周收盘后刷新、次日调仓（成本 0.10%）。

**七个注意点**：双低 ≠ 低风险；强赎是最大杀手（溢价率归零）；下修要区分「已下修 / 待下修」；回测转股价是当前值近似、看敏感性方向；成交额是 volume×close 估算；快照 15:20 更新、盘中看到的是上一交易日；收益温和（年化个位数、回撤可近 20%），不加杠杆。末尾补 T+0 / 无涨跌停 / 临停 / 流动性滑点与免责。

文案只写本页真实口径，不写泛泛的策略科普；N 随页面选择器联动（当前 20）。

**利润空间从哪来**（2026-12-11 追加，位于四步用法与注意点之间）：先讲收益结构是「下有底、上有弹性」的不对称，再按确定性列三类来源——债底（105 元、剩余 2~3 年的券折现后 88~92 元，最坏跌 10~15%，随时间抬升）、低溢价率买股性（溢价 10% 以内正股涨 50% 可跟 40~45%，溢价 40% 只跟 15%）、条款事件（下修 5~15% 一次性重估、强赎向 130 元收敛）；给典型赔率（105 元 / 溢价 8%：跌 10~15%、涨 60~80%，约 4:1~6:1）并附本策略回测三年 +11.11% / 年化 3.26% / 回撤 18.09%，说明干净池子超额已被磨薄、提收益只能放宽条件换风险；最后点双低陷阱（价格低因快违约、溢价低因正股没人要）与 2 亿以下小券 1~2% 价差。

数字口径与回测同源（`run_id: cbdl-20-weekly-1.0-1796916688108`，2023-08-21~2026-12-10），改动回测参数时需同步这段文案。

## 十八、回测参数可调 + 持仓缓冲（2026-12-11）

此前回测参数全写死在前端（只有 N 从榜单带过来，频率固定 weekly），用户只能看一个结论。本次把参数全部打开，并把「换仓时重合部分不强制卖出」做成可配置的缓冲档。

**参数面板**（回测 tab 顶部，改完点「运行回测」才生效，避免每次输入都触发重算）：

| 参数 | 默认 | 说明 |
|---|---|---|
| 持仓只数 N | 20 | 1~100 |
| 调仓频率 | 每周 | 每周 / 双周 / 每月（每月取月末最后一个交易日） |
| 持仓缓冲 | 1×（严格前 N） | 1×/1.5×/2×/3×，见下 |
| 双边费率 | 0.10% | 每次调仓双边合计，0~2% |
| 起始日期 | 2023-历史最早 | 2023-08-01 起 |
| 评级 ≥ | AA− | AA−/AA/AA+/AAA |
| 价格区间 | 80~130 | 下限必须小于上限，否则前端红字拦截、按钮置灰 |
| 剩余规模 ≥ | 2 亿 | 0~100 |

回测口径不含成交额与强赎过滤——历史截面没有这两个字段，页面上有明确标注，避免和榜单 126 只的口径混淆。

**持仓缓冲（解决「有重合不一定全换」）**：每期调仓时，老持仓只要还在当期的前 `N × buffer` 名内就继续持有（按排名截断到 N 只），只有跌出缓冲位才卖出，空出的仓位按双低顺序补入新券。持仓恒为 N 只。`buffer=1` 等价于原来的「严格前 N」，`buffer=2` 表示掉到第 21~40 名仍可留。

**换手与费用口径修正**：原实现按 `fee × max(turnover, 0.2)` 扣费，即使完全重合也扣 20%，属于过度保守；现改为 `fee × turnover`，首期建仓 turnover=1，之后按真实买卖只数计。因此 `buffer=1` 的结果从 +11.11% 修正到 +12.79%（年化 3.73%、回撤 -17.67%），差额来自 170 期里被多扣的成本，不是策略变好。

**实测对比**（N=20、weekly、2023-08-21~2026-12-10、AA−、80~130、2 亿）：

| 缓冲 | 累计 | 年化 | 最大回撤 | 夏普 | 平均换手 | 平均保留 |
|---|---|---|---|---|---|---|
| 1× | +12.79% | 3.73% | -17.67% | 0.45 | 11.5% | 89% |
| 2× | +16.04% | 4.63% | -15.43% | 0.56 | 4.2% | 96% |

缓冲 2× 把周换手从 11.5% 压到 4.2%，收益和回撤同时改善。**但不能把这当成 alpha**：少交易本身降低摩擦成本，改善幅度也依赖这一段行情；换手过低会削弱「每周刷新」的调仓意义，建议 1.5×~2× 之间取，不要为了好看调到 3×。

**新增展示**：结果区顶部一行「本次结果：20 只 · 每周 · 缓冲 1×N · 双边 0.10% · 起止日期」，参数改了但没重跑时追加「（与上方参数不一致，点「运行回测」更新）」；新增「平均保留」指标卡；最近 10 次调仓明细表（换手、保留、买入、卖出只数，悬停看具体券名），首期标注为建仓。

**接口**：`GET /api/convertible-bond/dual-low/backtest` 新增 `fee`、`end`、`min_rating`、`price_min`、`price_max`、`min_scale`、`buffer`；`rebalance` 增加 `monthly`（pattern 校验）；`price_min >= price_max` 返回 400。四档敏感性沿用同一套参数，仅 `conv_scale` 扰动。`run()` 落库的 `run_id` 追加 `b{buffer}` 便于区分。
