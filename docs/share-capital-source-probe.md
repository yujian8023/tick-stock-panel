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
