# P3-2 条款事件中心产品化

日期：2026-12-16
状态：已完成并上线测试环境；P3-2b 使用观察后的口径修订见 `docs/ai-assistant-p3-2b-event-audit.md`

## 1. 为什么做事件中心，而不是机会卡

P3-1b/1d/1e 的结论一致：可转债条款事件没有稳定正向边缘。

- 下修实际：T+1 买入 10 日 -0.58%（t -2.78），20 日 -0.64%，2026 样本外 -1.43%。
- 下修提议：10 日 +1.01%，剔除 2024 后仅 +0.10%，2026 样本外 +0.19%，且配对样本存在选择偏差。
- 强赎：公告后 10 日 -1.13%（t -2.22），持有到最后交易日 -1.02%。
- 回售：公告后 10 日 +0.01%（净 -0.09%）；268 个回售周期只有 8 个正折价，且全部在 2024 年。

因此 P3-2 不做“套利信号”，把四类事件整理成可追溯的信息流：

| 档位 | 事件 | 用途 |
| --- | --- | --- |
| 风险提示 | 强赎、下修实施 | 持仓退出、停止交易、下修后跑输 |
| 观察项 | 下修提议、回售公告 | 跟踪进度、申报期和折价，不当作买入信号 |
| 机会卡 | 固定为空 | 当前没有通过样本内外检验的正边缘 |

机会卡为空是产品结论，不是数据缺失。

## 2. 产品范围

在现有可转债菜单下新增二级页面 `/convertible-bond/events`，与“打新助手”“双低榜单”并列。不新建独立“套利雷达”总页，也不在前端重算事件。

页面只消费后端读模型，避免同一事件在多个页面出现不同口径。

## 3. 后端读模型

新增 `backend/app/services/convertible_bond_events.py`。

### 3.1 数据源

- `cb_conv_price_history`：下修实际事件与生效日、转股价变化。
- `cb_announcement_raw`：强赎、下修提议、回售公告；正文不在表内，只保留 `pdf_url`。
- `cb_instruments`：转债名称、正股代码、存续状态、摘牌日。

### 3.2 标题分类

沿用 P3-1c 的关键词分类：

- `downward_proposal`：董事会提议向下修正，含“拟向下修正”“提出方案”。
- `downward_trigger`：触发/预计触发/预计触及/预计满足下修或转股价格修正条件，不进入事件流。
- `downward_actual_ann`：向下修正转股价暨停复牌，含“转股价格修正”。
- `redeem`：提前赎回，含“提前赎回……暨即将停止交易”。
- `put`：可选择回售。

以下归入噪声，不进入事件流：

- 回售结果、回售期满/结束/完成、回售情况。
- 强赎结果/完成/情况。注意：“提前赎回……暨即将停止交易”是强赎提示，不是噪声。
- 风险提示、评级、违约、暂停转股、更正、核查意见、关注。

### 3.3 公告到转债的映射

按以下顺序消歧，任何一步命中不唯一都丢弃，不猜代码：

1. 公告显式 `bond_code`。
2. 正股代码 + 公告日处于该券存续期，且唯一。
3. 完整标题匹配存续转债简称，取最长命中且唯一。

### 3.4 去重

- 强赎、回售、下修提议：同一券合并为一条。`event_date` 取窗口内首次提示，`notice_date`、标题、状态和公告取最新一条；这样既不刷屏，也不会把第 N 次提示误当成事件首次发生。
- 下修实际：按生效日逐条保留，因为每次下修都是独立价格变化。

### 3.5 三档与证据

- `redeem`、`downward_actual` → `risk`。
- `downward_proposal`、`put` → `watch`。
- `opportunity` 固定为空。

每条事件带 `action` 和 `evidence`，证据直接引用 P3-1d/1e 的历史结论，前端不需要再写一套判断。

### 3.6 返回字段

顶层：`generated_at`、`window`、`count`、`stats`、`tier`、`event_type`、`items`。

`stats`：`total`、`risk`、`watch`、`opportunity`、`by_type`。

事件字段：`code`、`name`、`stock_code`、`event_type`、`event_label`、`tier`、`tier_label`、`event_date`、`notice_date`、`status`、`title`、`summary`、`action`、`evidence`、`metric_label`、`metric_value`、`change_pct`、`announcement_id`、`source_url`。

`event_date` 为窗口内首次提示日（下修实际为转股价生效日）；`notice_date` 为同一券最新提示日。两者在多次提示场景下可以不同。

下修实际允许生效日比今天晚 7 天，标记“待生效”；已实施标记“已实施”。

## 4. API

`GET /api/convertible-bond/events`

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `days` | 180 | 回看 1~3650 天 |
| `tier` | all | `all` / `risk` / `watch` / `opportunity` |
| `type` | all | `all` / `redeem` / `downward_actual` / `downward_proposal` / `put` |

非法枚举由 FastAPI pattern 返回 422；服务层 `ValueError` 转 400。

单测 `backend/tests/test_convertible_bond_events.py` 覆盖标题分类边界、公告映射、三档统计、筛选、空机会卡、非法参数，容器内 `pytest` 2 passed。

## 5. 前端页面

新增 `frontend/src/pages/ConvertibleBondEvents.tsx`。

- 标题“条款事件中心”，右侧 30/90/180 天窗口与刷新按钮，默认 90 天。
- 顶部说明：只上线风险/观察，机会卡为空；强赎/回售/下修提议事件日取窗口内首次提示，最新公告列为最新提示；下修实施按生效日。
- 4 个统计卡：全部、风险提示、观察项、机会卡。
- 三档 tab + 四类事件 chip，均带数量。
- 表格列：事件日（含最新公告日差异）、档位、转债、事件与说明、关键数据、最新公告 PDF。
- “建议动作”并入事件说明下方，避免窄视口横向滚动；表格最小宽度 820px。
- 机会卡 tab 显示专门空态，引用 P3-1b/1d/1e 的负结论。
- 底部 `<details>` 逐条列出四类事件研究结论。
- 已接入 `setPageContext`，给 AI 助手提供窗口、筛选、统计和最新 5 条事件。

路由与导航：

- `frontend/src/router.tsx`：新增 lazy 页面、`/convertible-bond/events` 路由与核心路径。
- `frontend/src/components/Layout.tsx`：可转债分组新增“条款事件”。
- `frontend/src/custom/assistant/AssistantLauncher.tsx`：页面标题映射为“可转债条款事件中心”。
- `frontend/src/lib/api.ts`：新增 `CbEventTier`、`CbEventType`、`CbEventItem`、`CbEventsResponse` 与 `api.cbEvents()`。

## 6. 数据与验收

### 6.1 API 实测

| 窗口 | 总数 | 风险 | 观察 | 机会 | 强赎 | 下修实施 | 下修提议 | 回售 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 30 天 | 42 | 19 | 23 | 0 | 2 | 17 | 13 | 10 |
| 90 天 | 90 | 32 | 58 | 0 | 4 | 28 | 35 | 23 |
| 180 天 | 183 | 79 | 104 | 0 | 19 | 60 | 57 | 47 |
| 365 天 | 335 | 194 | 141 | 0 | 103 | 91 | 72 | 69 |

365 天映射：相关公告 1,522 条，映射 1,512 条，未映射 10 条，全部为“九丰定01”（不在 `cb_instruments` 的定向可转债）。

90 天窗口补充统计：

- 覆盖 57 只转债，事件日 2026-09-17~2026-12-17（含 1 条 2026-12-17 待生效）。
- 90 条事件全部有 `source_url` 和 `notice_date`；23 条最新公告晚于首次事件日（多轮提示合并，属预期）。
- 30 条带 `metric_value`，28 条带 `change_pct`。
- 状态：提议 35、已实施 27、回售公告 23、强赎中 2、已退市 2、待生效 1。

### 6.2 页面实测

- 测试账号 `p0t***@lazhuzai.com`（free）登录后打开 `/convertible-bond/events`。
- 统计卡、三档 tab、类型 chip、表格、公告链接、研究口径均正常。
- “机会卡”空态正常；风险筛选显示 32 条；强赎筛选显示 4 条。
- 1111px 视口下表格无横向截断，“最新公告”列可见。
- 页面错误日志 0 条。

### 6.3 构建与部署

- `npm run build` 通过（tsc -b + vite build）。
- 后端文件 `docker cp` 到容器 `/app/app/`，前端 `dist/` 到 `/app/static/`，重启 `tsp`，`/health` 200。
- `npm run lint` 不可用：仓库没有 `eslint.config.*`，未作为验收依据；以构建和浏览器实测为准。

## 7. 已知限制

- 事件映射依赖标题关键词和简称匹配，标题写法异常时宁可丢弃，可能漏事件。
- 公告表没有正文，页面只链接巨潮 PDF；回售价等明细需另行解析。
- 强赎事件多数没有可靠 `redeem_dt`，页面用摘牌日作为退出参考。
- 同一券的强赎/回售/下修提议合并为一条：显示窗口内首次事件日和最新公告，但历史提示次数不单独展开。
- 长窗口会把同一券的多轮提示合并；当前页面最大 180 天，365 天 API 需要后续按周期切分。
- 机会卡为空；回售正折价未建模信用风险、回售违约、申报失败和真实冲击成本。
- 90 天默认会渲染 90 行，页面较长，暂未做分页或虚拟滚动。
- 页面只做信息整理，不构成投资建议。

## 8. 变更文件

- `backend/app/services/convertible_bond_events.py`（新增；P3-2b 修订分类与合券口径）
- `backend/app/api/convertible_bond.py`（新增 `/events`）
- `backend/tests/test_convertible_bond_events.py`（新增；P3-2b 扩充断言）
- `frontend/src/pages/ConvertibleBondEvents.tsx`（新增；P3-2b 修订首次/最新说明）
- `scripts/p3_2b_event_audit.py`（P3-2b 新增审计脚本）
- `docs/ai-assistant-p3-2b-event-audit.md`（P3-2b 结论文档）
- `frontend/src/lib/api.ts`
- `frontend/src/router.tsx`
- `frontend/src/components/Layout.tsx`
- `frontend/src/custom/assistant/AssistantLauncher.tsx`
