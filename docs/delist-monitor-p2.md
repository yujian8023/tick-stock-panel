# 退市监控 P2 前端落地记录

> 2026-12-23。承接 [`delist-monitor-plan.md`](./delist-monitor-plan.md) 与 [`delist-monitor-p1.md`](./delist-monitor-p1.md)。状态：前端完成、已构建、已部署到本地 `3018`；真实登录态 E2E 待补。

## 1. 交付内容

| 文件 | 作用 |
| --- | --- |
| `frontend/src/pages/DelistMonitor.tsx` | 退市监控整页：统计卡、风险监控/已退市案例 Tab、筛选、表格、分页、口径说明 |
| `frontend/src/components/delist/RiskBadge.tsx` | 五级风险徽标与统一文案 |
| `frontend/src/components/delist/DelistDetailDrawer.tsx` | 右侧详情抽屉：价格走势、规则清单、财务表、口径缺口 |
| `frontend/src/lib/api.ts` | 退市 API 客户端与 `Delist*` 类型 |
| `frontend/src/lib/queryKeys.ts` | `delistSummary / delistMonitor / delistDetail / delistCases` |
| `frontend/src/lib/format.ts` | `fmtBigNum` 支持负数分档 |
| `frontend/src/router.tsx` | `/delist-monitor` 懒加载路由与 `CORE_ROUTE_PATHS` |
| `frontend/src/components/Layout.tsx` | 「行情分析」组新增「退市监控」，`ShieldAlert` 图标 |
| `frontend/src/pages/settings/MenuSettings.tsx` | 内置页面注册，架构标记 `ext` |
| `backend/app/services/delist_monitor.py` | 配合前端修 `pct_chg` 小数口径、`rule` 前缀匹配、财务规则文案格式化 |
| `backend/tests/test_delist_monitor.py` | 补 T/F 前缀筛选与 `pct_chg` 小数口径断言 |

## 2. 页面结构

### 2.1 顶部

- 标题「退市监控」+ A 股标识 + 数据截至日。
- 刷新按钮：失效 `delist*` 查询，不触发后端重建。
- 五个统计卡：
  - 已触发（可点，切 `level=triggered`）
  - 高危（可点，切 `level=high`）
  - 1 元临界（展示 `near_price`，低于 1.2 元）
  - 市值临界（展示 `near_mv`，低于红线 120%）
  - 风险池（可点，切 `level=flagged`，显示监控域总数）

### 2.2 风险监控 Tab

- 等级 Chip：风险池 / 已触发 / 高危 / 预警 / 观察 / 全部。
- 筛选：板块、规则类型（交易类 `T` / 财务类 `F`）、ST 状态、代码或名称、排序。
- 排序：风险优先、面值天数、市值天数、距 1 元、距市值线、市值、营收、名称。
- 表格列：标的（名称+代码+板块+停牌标记）、等级、最新价/涨跌幅、面值连续、总市值/红线、营收 TTM、命中规则与标签。
- 行点击或名称点击打开右侧详情抽屉；表格不再单独放「操作」列，避免窄屏横向滚动遮挡。
- 底部分页 + 快照构建时间 + 口径说明 + 数据覆盖入口。

### 2.3 已退市案例 Tab

- 年份筛选：2026 → 2020。
- 板块筛选：全部/主板/创业板/科创板/北交所。
- 表格列：标的、板块、上市日期、退市日期；表头 sticky。
- 案例行只做展示，不打开详情：`/api/delist/detail` 只覆盖当前快照，已退市标的没有快照行，避免点击后落到「未找到该标的快照」。

### 2.4 详情抽屉

- 头部：名称、风险徽标、ST 类型、停牌标记、代码、板块、上市日期、命中规则。
- 指标卡：最新价、涨跌幅、总市值、成交额。
- 连续天数卡：连续低于 1 元/剩余天数、连续低于市值线/红线。
- 62 日收盘价走势：1 元虚线、最新收盘点、首尾日期与最新价。
- 规则清单：T01 面值、T02 市值、T03 成交量、F01 年报组合、F02 TTM、F03 净资产。
- 财务表：利润表最近 6 期、资产负债表最近 6 期。
- 口径缺口与免责声明。
- 支持 Escape/关闭按钮/遮罩关闭；`z-[60]` 保证在 AI 助手悬浮按钮之上。

## 3. 本轮修正

1. **涨跌幅口径统一为小数。** 后端快照 `pct_chg = close / prev_close - 1`，前端 `fmtPct` 再乘 100。修复了 UI 出现 `-2054.79%` 的问题，现在显示 `-20.55%`。
2. **营收 TTM 负数格式化。** `fmtBigNum` 增加负号与绝对值分档，`-39069659` 显示为 `-3907万`，`-3.71亿` 同理。
3. **规则筛选支持前缀。** `query(rule=...)` 用 `startswith` 匹配 `rule_hits`，前端「交易类/财务类」直接传 `T`/`F`；精确规则 `T01`/`F01` 也可用。
4. **Tailwind token 修正。** 新增组件里误用了不存在的 `bg-card`、`text-warn`、`border-warn`、`bg-warn`，导致抽屉背景透明、预警色失效；统一改为 `bg-surface`、`text-warning`、`border-warning`、`bg-warning`。
5. **Sparkline 颜色修正。** SVG `stroke="var(--danger)"` 拿到的是 HSL 分量而不是颜色，改为 `hsl(var(--danger))` / `hsl(var(--accent))`，走势线与 1 元虚线恢复渲染。
6. **抽屉层级修正。** 从 `z-50` 提到 `z-[60]`，避免被右下角 AI 助手按钮压住。
7. **表格列修正。** 去掉空的「操作」表头和单元格，最小宽度从 `960px` 降到 `820px`；1111px 视口下 7 列完整可见。
8. **案例表列修正。** 删除多余的「查看案例」单元格，表头与数据列改为 4 列，年份扩展到 2020。
9. **财务规则文案可读化。** F01 备注从 `营收 669317064.17，亏损 -123957926.86` 改为 `营收 6.69亿，净利润 -1.24亿；扣非未接入`。
10. **交易类差额补百分号。** T01/T02 的 `gap` 是百分比点，UI 显示 `-42.00%` / `-13.00%`。

## 4. 验证

### 4.1 构建

```bash
cd frontend && npm run build
```

通过；仅保留既有的 chunk 过大与 `ease-[cubic-bezier(...)]` 歧义警告。

### 4.2 后端测试

```bash
docker cp backend/tests/test_delist_monitor.py tsp:/tmp/test_delist_monitor.py
docker exec -i -w /app -e PYTHONPATH=/app:/tmp tsp /app/.venv/bin/python - <<'PY'
# 等价 pytest runner：按签名给 tmp_path 传临时目录
PY
```

结果：**6/6 passed**。

### 4.3 服务层筛选核对

在容器内直接调用 `delist_monitor.query`：

| 条件 | total | 首行 |
| --- | --- | --- |
| `level=triggered` | 4 | *ST清越 |
| `level=high` | 97 | 萃华退 |
| `level=watch` | 61 | *ST康乐 |
| `level=observe` | 8 | ST瑞贝卡 |
| `level=flagged, rule=T` | 25 | *ST清越 |
| `level=flagged, rule=F` | 106 | *ST岭南 |
| `level=flagged, st=true` | 110 | *ST清越 |
| `level=flagged, st=false` | 60 | 金科股份 |
| `level=flagged, board=star` | 6 | *ST清越 |
| `level=all, q=茅台` | 1 | 贵州茅台 |

`cases(year=2026/2025/2024)` 分别返回 `23/29/52` 条，年份筛选在服务层生效。

### 4.4 浏览器视觉验收

内置浏览器在 `http://127.0.0.1:3018/delist-monitor`，用临时 Service Worker mock 登录态与退市接口，1111×851 视口检查：

- 统计卡：`4 / 97 / 42 / 11 / 170`，监控域 `5588`。
- 风险表：首屏 50 行，共 170 条 / 4 页；7 列完整显示，无横向遮挡。
- 详情抽屉：首行 `*ST清越 688496.SH` 打开正常；价格走势线、1 元虚线、T01/T02/T03/F01/F02/F03 规则、利润表/资产负债表、口径缺口均渲染。
- 已退市案例 Tab：2026 年默认，337 条（mock 未按 query 过滤；真实服务层 2026 年为 23 条），4 列表头与数据对齐，长列表内部滚动。

验收中发现并已修复：抽屉透明、预警色失效、Sparkline 空白、抽屉被 AI 按钮遮挡、空「操作」列、案例表 4 表头对 5 单元格、涨跌幅百分数二次放大、营收负数未格式化。

临时 mock 已清理：容器 `/app/static/sw-test.js`、宿主 `/tmp/sw-test.js`、`/tmp/delist_mock.json` 均已删除，Service Worker 已注销。

## 5. 已知限制

- **真实登录态 E2E 未完成。** 内置浏览器与用户 in-app 浏览器不共享登录态，打开本地 `3018` 会跳 `/login`；`browserControl` 登录请求此前超时。当前页面验收基于临时 mock，API 契约与服务层数据已单独核对。
- **已退市案例行不做详情跳转。** 当前 `detail` 只读当前快照；要做案例详情，需要下一步让 `detail/history` 支持 `universe_delisted` 回退，或在案例表单独读历史行情。
- **退市原因未分类。** 案例库只给代码、名称、板块、上市/退市日期，原因需结合公告核对。
- **规范类/重大违法类未接入。** 页面只覆盖交易类与财务类量化预筛，已在口径说明中标注。

## 6. 下一步建议

1. **P3 案例详情**：`detail/history` 对已退市标的回退到 `universe_delisted` + 历史 K 线，案例表恢复点击查看退市前 120 日走势。
2. **P3 规则命中率回测**：用 `cases` + 历史行情回放 T01/F01 等规则，统计提前天数、误报率，回答「这套规则到底有没有用」。
3. **P4 提醒**：对 `triggered` 与剩余 ≤5 日的 `high` 做每日盘后推送（站内/飞书），复用现有定时任务。
4. **数据治理**：补 `萃华退 002731.SZ` 这类「名称已带退但未进 `universe_delisted`」的样本，确认是退市整理期还是名录缺失。
