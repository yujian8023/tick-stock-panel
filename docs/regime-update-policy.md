# 市场环境（regime）更新策略与自动重算（2026-11-19）

## 1. 数据来源与口径

regime 不拉外部数据，是**本地聚合计算**：以 `kline_daily_enriched`（日K + 复权 + 涨停/五档等 enriched 字段）按交易日聚合出环境指标（涨停/跌停、炸板、封板率、连板梯队、涨跌家数、量能、MA20 上方占比、强弱分布、四维得分），产出 `state`（强势/偏强/震荡/偏弱/弱势）+ `phase`（情绪周期阶段），落盘 `data/regime_history/part.parquet`。

## 2. 四个更新入口（现状）

| 入口 | 时间 / 触发 | 范围 | 开关 |
|---|---|---|---|
| 上午收盘后自动补算（**本次新增**） | 工作日 **11:35** | 只补**缺口**（enriched 有、regime 没有的交易日），不做 stale 重刷 | `pipeline_regime_enabled` |
| 盘后自动补算 | 工作日 **15:35**（盘后管道 Step 2.6） | 缺口 + stale（enriched 被覆写的天） | `pipeline_regime_enabled` |
| 页面「重算」 | 手动，**仅管理员** | 不传区间 = **强制全量**（enriched 最早日 → 今天），并重算概念+行业主线全区间 | 不受开关影响 |
| 应用启动 | — | **不做**（代码中无 startup 补算） | — |

> 11:35 只补缺口的原因：上午 11:30 收盘，当日日K（含 enriched）要盘后才生成，午间重算的实际作用是"把漏算/新增的天补齐"；若按 mtime 判 stale，会把全部历史重刷一遍（约 3 分钟 CPU），午间和盘后都不划算。

## 3. 增量算法

`compute_regime_incremental(repo, data_dir, *, today=None, include_stale=True)`：

- **缺口**：`enriched_date_set(repo) - existing_dates`（且 ≤ today）
- **stale**：`detect_stale_dates` —— enriched 分区 parquet 的 mtime > regime parquet 的 mtime 即判脏；`include_stale=False` 时跳过（早盘用）
- 取 `missing ∪ stale`，按区间批量算 → `upsert_regime_history`（按 date 覆盖）→ `refresh_phase_labels`（阶段需整段重刷）
- 盘后管道算完会检测「末两日阶段是否切换」，切换则推告警（退潮/冰点为 warn）

## 4. 读取侧

- `GET /regime/history` 有 **5 秒**后端内存缓存，写入后 `invalidate_regime_cache()` 失效
- 前端 `staleTime = 5 分钟`，**不轮询**；重算结束后 invalidate 全部 regime 查询
- `GET /regime/latest` 返回最新一日行（含 `computed_at`）

## 5. 本次改动

| 文件 | 改动 |
|---|---|
| `backend/app/services/regime_builder.py` | 每行写入 `computed_at`（`YYYY-MM-DD HH:MM:SS`，本次计算时间）；`compute_regime_incremental` 增加 `include_stale` 参数，早盘可只补缺口 |
| `backend/app/jobs/daily_pipeline.py` | 新增 `morning_regime` 定时任务：工作日 11:35（上午收盘后 5 分钟），`include_stale=False`，受 `pipeline_regime_enabled` 控制；日志 `morning regime: N days` |
| `frontend/src/lib/api.ts` | `RegimeRow` 增加 `computed_at?: string \| null` |
| `frontend/src/pages/Regime.tsx` | 「最新状态」卡头显示 `年月日 + 时分秒`（无 `computed_at` 的旧数据仍只显示日期） |

权限：页面「重算」按钮为 `{isAdmin && ...}`（此前已收口），普通用户不渲染；后端 `POST /api/regime/recompute` 在前缀 `/api/regime/` 下被写操作闸拦截，普通用户返回 403 `ADMIN_ONLY`。

## 6. 实测

- 早盘任务注册：重启日志 `Added job "start_scheduler.<locals>._morning_regime_task"`（16:11:54）
- 单日重算（2026-11-19）返回 `{"ok":true,"computed":1,"phase_days":5313,"mainline_rows":11}`，`GET /regime/latest` → `computed_at = 2026-11-19 16:12:40`
- 页面「最新状态」显示 `2026-11-19 16:12:40`（截图确认）
- 普通用户（evilson，role=free）调 `POST /regime/recompute` → 403 `{"detail":"该功能仅管理员可操作, 数据由管理员统一维护","code":"ADMIN_ONLY"}`

## 7. 已知问题

**stale 检测按全局 mtime 比对，会退化为全量重算。**
盘后管道会重写全部 `kline_daily_enriched` 分区，其 mtime 全部晚于 regime parquet → 该日全部判脏。实测日志：

```
regime incremental: compute 5275 days (missing=0, stale=5275)
compute_regime: 5313 days        # 15:39:55 → 15:43:06，约 3 分 11 秒
```

功能正确但代价高（每天全量重写一遍），也解释了"同一天出现盘中版 / 收盘版"的成因。若要优化，可改为**按日指纹**（记录每日 enriched 的行数、涨停数、成交额等签名，签名变化才算脏），仅重算真正变化的天。
