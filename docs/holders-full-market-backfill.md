# 十大股东全市场补全（财务分析 → 股权关联共用数据层）

## 背景

财务分析页的「十大股东 / 十大流通股东」此前是**单只按需缓存**：用户点一次补齐，才抓这一只，
落库只有 4–5 只标的、共 2,000 行。而股权关联（实控人/十大股东）方案要求一次拿到全市场快照。
两张表口径必须同源，否则同一只股票在两个页面会显示不同期数与不同行数。

本次把 `financials/holders` 从「按需缓存」升级为「按报告期整表快照」，财务页与后续股权关联
模块读同一份数据。

## 数据源与抓取方式

| 项 | 值 |
| --- | --- |
| 十大股东 | `datacenter-web.eastmoney.com/api/data/v1/get`，`reportName=RPT_F10_EH_HOLDERS`，比例字段 `HOLD_NUM_RATIO`（占总股本） |
| 十大流通股东 | 同上，`reportName=RPT_F10_EH_FREEHOLDERS`，比例字段 `FREE_HOLDNUM_RATIO`（占流通股本） |
| 过滤 | `filter=(END_DATE='YYYY-MM-DD')`，按报告期整表分页，不逐只请求 |
| 分页 | `pageSize=1000`、`sortColumns=SECUCODE,HOLDER_RANK`，2026-09-30 一期约 57 页 / 1,000 行每页 |
| 并发 | 3 并发 + 指数退避（东财深层分页会返回 `9701 服务器繁忙`，实测 4 并发时 101 页以后连续失败） |
| 请求头 | `User-Agent: Mozilla/5.0`、`Referer: https://emweb.securities.eastmoney.com/`，需自动解压 |

一期（两个 board）实测 **24–38 秒** 抓完，0 失败。

## 落库口径

表：`data/financials/holders/part.parquet`，与既有列保持一致并新增 `holder_code`：

```
symbol, board(total|float), period_end, rank, holder_name, holder_type,
shares, ratio, change_text, change_ratio, market_cap, notice_date, holder_code, source
```

三条硬规则：

1. **按报告期整表替换**：写盘时先删掉该 `period_end` 的全部行，再并入库中其它期；
   不能沿用单只补齐的「按 symbol 整体替换」，否则会把该股其它报告期一起删掉。
2. **整期成功才写盘**：任一页重试后仍失败就抛错并保留旧数据，避免写出半张表。
3. **只认季末报告期**：东财个别记录的 `END_DATE` 是「变动日」（如 2022-10-13），
   与季报口径不可比，映射阶段直接丢弃。历史遗留的 138 行非季末数据已清理。

完整性判据：**落库行数 == 上游 `count`**。注意不能按 `(symbol, rank)` 去重 ——
同一标的第 10 名常有多人并列相同持股数（如 600955.SH 2026-09-30 第 10 名并列 15 人，
一期共 24 行/board），按 rank 去重会一次丢掉 748 行真实股东。

## 代码改动

| 文件 | 改动 |
| --- | --- |
| `backend/app/services/share_holders_em.py` | 抽出 `_rows_from_records`（单只与整表共用映射）、`_is_quarter_end`；新增 `_fetch_bulk_page`（退避重试）、`_bulk_fetch_board`、`sync_period`（整期抓取 + 按期中替换 + `_em_meta.json` 记 `_bulk` 统计） |
| `backend/app/api/financials.py` | 新增 `POST /api/financials/holders/sync-period?period_end=YYYY-MM-DD`（`require_admin`，仅接受季末报告期） |
| `frontend/src/components/financials/StockFinancialDetail.tsx` | 股东表 `key` 由 `period_end-rank` 改为 `period_end-rank-index`，避免并列名次触发 React 重复 key |

单只按需补齐（`POST /holders/backfill`、7 天 TTL）保留，作为新上市/补漏的兜底通道；
其写入同样走季末过滤与按 `symbol` 替换。

## 实测覆盖（本次回补）

| 报告期 | 十大股东 | 十大流通股东 | 标的数 |
| --- | --- | --- | --- |
| 2026-09-30 | 56,631 | 56,559 | 5,665 |
| 2026-06-30 | 56,523 | 56,177 | 5,662 |
| 2026-03-31 | 55,827 | 55,865 | 5,604 |
| 2025-12-31 | 56,217 | 55,613 | 5,651 |

落库合计 **450,874 行 / 5,695 只 / 20 个报告期**（4 期全市场 + 3 只早期标的的季报历史）。
四期行数与上游 `count` 完全一致，无缺口。

## 验证

- 服务层：4 期 `sync_period` 全部 `ok=True`，`rows == count` 逐 board 对齐。
- 覆盖率：5,665 / 5,932 = 95.5% 标的有 2026-09-30 十大股东（其余为无股东披露的新股/停牌股）。
- 接口：`GET /api/financials/holders?symbol=...` 读同一路径，未改代码即返回 4 期；
  `POST /holders/sync-period` 已注册并在未登录时返回 401（管理员专用）。
- 前端：`npm run build` 通过，`dist` 已部署到容器 `/app/static`，后端已重启加载新路由。

## 遗留

- 尚未接入盘后调度：季报披露期（4/8/10 月）需人工或后续 P1 调度调用 `sync-period` 滚动补当期。
- 股权关联的实控人表（`sjkzr`）仍未落库，属 P1 范围；届时 `holders` 直接复用本表。
- 财务页「股本」Tab 仍是单只按需缓存（4 只），待 P4 一并改为全市场快照。
