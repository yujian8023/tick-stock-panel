# 退市监控 P2.5 收口记录：排序、临界筛选、时区与整理期归属

> 2026-12-23。承接 [`delist-monitor-p2.md`](./delist-monitor-p2.md)，基线提交 `8cec8c74`。状态：代码、单测、构建、部署、beta 页面验收完成；本文记录本轮 4 个收口项及验证结果。

## 1. 本轮解决的问题

| 问题 | 改前 | 改后 |
| --- | --- | --- |
| 「距 1 元 / 距市值线」排序方向错误 | 选「距 1 元」首行是 `*ST禾信 688622.SH`，最新价 `117.00`，真正接近 1 元的股票排在后面 | 后端按绝对距离 `abs(price_gap_pct)` / `abs(mv_gap_pct)` 排序，默认升序；首行变为 `ST易购 002024.SZ`（`1.00`） |
| 「1 元临界 / 市值临界」像按钮但不能点 | 统计卡只有展示，没有 `onClick`，后端也没有对应过滤参数 | 两张卡可点击切换筛选；后端新增 `near=price/mv`，再次点击取消 |
| 快照构建时间显示 UTC | 页面显示 `2026-12-23 13:32`，实际为 UTC | 页面统一用 `cnDateTimeFromUtc` 转北京时间，显示 `2026-12-23 23:09` |
| `萃华退 002731.SZ` 混在高危列表 | 被当作普通高风险股，污染高危统计 | 识别为退市整理期，风险等级降为 `observe`，单独统计，默认不进入前瞻风险池，可按「退市整理期」筛出 |

## 2. 口径与行为

### 2.1 交易状态

快照新增 `delist_status` 字段，取值：

| 值 | 含义 | 是否进入默认风险列表 |
| --- | --- | --- |
| `normal` | 正常交易 | 是 |
| `delisting` | 退市整理期 | 否，默认 `status=normal` 排除；`status=delisting` 单独查看 |
| `delisted` | 已摘牌 | 否，`build_snapshot` 已按 `delist_date <= as_of` 剔除，不写入快照 |

识别规则：

1. `delist_date` 已到或早于快照日 → `delisted`；
2. 证券简称末尾为「退」→ `delisting`；
3. 其余 → `normal`。

这是**启发式**，当前未接交易所退市整理期公告。该缺口已写入快照 `meta.gaps` 和详情抽屉的「口径缺口」：

> 退市整理期按证券简称末尾“退”识别，未接交易所整理期公告。

整理期标的即使满足 `T01/T02`，也只追加「退市整理期」标签，风险等级强制降为 `observe`，`risk_label` 写为「退市整理」，避免继续污染「高危」。

### 2.2 统计口径

- 五级 counts、`flagged`、`near_price`、`near_mv` 只统计 `delist_status == normal`；
- `meta.delisting` / `summary.delisting` 单独记录整理期数量；
- 顶部「风险池」提示追加「整理期 1」，让用户知道这个数不在风险池里。

### 2.3 查询参数

`GET /api/delist/monitor` 新增：

| 参数 | 允许值 | 默认 | 说明 |
| --- | --- | --- | --- |
| `status` | `normal / delisting / all` | `normal` | 交易状态 |
| `near` | `price / mv / 空` | 空 | `price` 过滤 `close < 1.2`；`mv` 过滤 `total_mv < mv_line × 1.2` |
| `order` | `asc / desc / 空` | 空 | 空时按字段语义推导 |

排序默认方向：

- `price_gap`、`mv_gap`、`name` → `asc`；
- 其余 → `desc`。

`price_gap` / `mv_gap` 使用绝对距离排序，避免高价股因为负向距离绝对值大而排在最前。

## 3. 代码改动

| 文件 | 改动 |
| --- | --- |
| `backend/app/services/delist_monitor.py` | 快照版本 `v1 → v2`；新增 `delist_status_of`、`delist_status` 字段、整理期降级、`status/near` 查询、绝对距离排序、正常交易统计；旧 v1 快照读取时补 `normal` |
| `backend/app/api/delist.py` | `/api/delist/monitor` 新增 `status`、`near` 参数与校验；`order` 允许空字符串 |
| `backend/tests/test_delist_monitor.py` | 补整理期识别、等级降级、默认排除、`status/near` 过滤与排序方向断言；共 7 个测试 |
| `frontend/src/lib/api.ts` | `DelistSummary.delisting`、`DelistRow.delist_status`；`delistMonitor` 增加 `status/near` |
| `frontend/src/pages/DelistMonitor.tsx` | 临界卡点击筛选、交易状态下拉、排序方向提示、北京时间格式化、整理期标签、重置条件扩展 |
| `frontend/src/components/delist/DelistDetailDrawer.tsx` | 详情标题徽标支持「退市整理」 |
| `docs/delist-monitor-p2.5.md` | 本文 |

## 4. 验证

### 4.1 后端单测

```bash
docker cp backend/tests/test_delist_monitor.py tsp:/tmp/test_delist_monitor.py
docker exec -i tsp sh -lc 'cd /app && uv run --with pytest python -m pytest /tmp/test_delist_monitor.py -q'
```

结果：**7 passed in 0.40s**。

> 运行时 `/app/.venv` 没有 pytest，必须用 `uv run --with pytest`。

### 4.2 前端构建

```bash
cd frontend && npm run build
```

结果：构建成功，入口产物 `assets/index-YyyjUCaR.js`；只有既有的 Tailwind ambiguous class 与 chunk > 500 kB 警告，无新增错误。

### 4.3 部署与快照

- `./scripts/local_deploy.sh --be-only`：同步 `backend/app/api/delist.py`、`backend/app/services/delist_monitor.py`，健康检查通过。
- `./scripts/local_deploy.sh --fe-only`：覆盖容器 `/app/static`，健康检查通过。
- 容器内重建快照：`build_snapshot(Path('/app/data'))`。

新快照 `meta.json`：

```json
{
  "version": "v2",
  "as_of": "2026-12-23",
  "built_at": "2026-12-23T15:09:20.789105+00:00",
  "universe": 5588,
  "counts": {"triggered": 4, "high": 96, "watch": 61, "observe": 8, "none": 5418},
  "flagged": 169,
  "delisting": 1
}
```

对应北京时间：`2026-12-23 23:09`。

### 4.4 beta 页面验收

在 `https://beta.lazhuzai.com/delist-monitor` 用已登录的内置浏览器完成，1111×851 视口。

| 操作 | 结果 |
| --- | --- |
| 刷新页面 | 统计卡 `已触发 4 / 高危 96 / 1 元临界 41 / 市值临界 10 / 风险池 169`，快照构建 `2026-12-23 23:09` |
| 点击「1 元临界」 | 列表 `共 41 条 · 第 1 / 1 页`，不再混入 117 元的高价股 |
| 排序切到「距 1 元」 | 方向提示 `↑`；首行 `ST易购 002024.SZ`（`1.00`）、`ST合力泰 002217.SZ`（`1.00`）、`ST云网 002306.SZ`（`1.01`） |
| 点击「市值临界」 | 列表 `共 10 条 · 第 1 / 1 页` |
| 交易状态切「退市整理期」 | 仅 `萃华退 002731.SZ` 1 条；名称行、等级徽标、详情标题均显示「退市整理」；详情抽屉口径缺口出现整理期识别说明 |
| 交易状态切回「正常交易」 | 恢复 `共 169 条`，`萃华退` 不再出现 |
| 点击「重置筛选」 | 风险池恢复 `169` 条 |

> 部署后浏览器需要重新加载才会拿到新 bundle；验收时首次刷新后旧页面仍显示 `97/170/42/11`，reload 后即为上述新结果。

## 5. 已知限制

- **整理期识别是启发式。** 只按证券简称末尾「退」判断，未接交易所退市整理期公告；简称异常或尚未改名的标的可能漏判/误判。
- **`萃华退` 的交易所状态未逐条核对。** 本轮只把它归入整理期并从风险池剔除，未用交易所公告确认其整理期起止日。
- **整理期默认不出现在风险列表。** 这是本轮的产品选择；如需默认展示，可把默认 `status` 改为 `all`，但会重新混入前瞻风险池。
- **临界阈值写死。** `near=price` 为 `close < 1.2`，`near=mv` 为 `total_mv < mv_line × 1.2`，暂未做成可配置参数。
- **案例库仍未补退市原因。** `universe_delisted` 只有代码、名称、板块、上市/退市日期；`萃华退` 也不在案例库中。
- **无每日快照历史与自动重建。** 当前依赖手动重建；P3 再接定时任务与历史快照。

## 6. 下一步

1. **P3 规则回测**：用 `cases` + 历史行情回放 T01/F01，统计提前天数、误报率，回答规则是否有效。
2. **P3 案例详情**：`detail/history` 对已退市标的回退到 `universe_delisted` + 历史 K 线。
3. **整理期公告接入**：用交易所公告替代简称启发式，补整理期起止日与退市原因。
4. **日更与提醒**：盘后自动重建快照，对 `triggered` 与剩余 ≤5 日的 `high` 推送站内/飞书提醒。
