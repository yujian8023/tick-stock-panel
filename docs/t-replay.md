# 分时回放剧场（P1-2）

> 落地：2026-12-02 ｜ 页面 `/t-replay`（量化策略组）｜ 后端 `GET /api/intraday/t-replay`
> 可见范围：**仅管理员**（导航项对非管理员隐藏 + 页面守卫 + 接口 `require_admin` 403）
> 规划出处：`docs/open-source-integration-plan.md` P1-2

## 一、做了什么

把「做T信号 → 逐笔成交」在分时图上按时间回放：播放/暂停/倍速（1/2/4/8x）、进度条拖拽、
图上信号点与成交点、右侧滚动成交流水（买入 / 卖出 / 止盈 / 止损 / 尾盘平T / 费用 / 持仓 /
已实现 / 本轮盈亏），并保证**图上标记与日志来自同一份信号**（同一接口一次返回）。

- 页面：`frontend/src/pages/TReplay.tsx`（路由 `/t-replay`，左侧导航「回放剧场」）
- 接口：`backend/app/api/intraday.py` → `intraday_t_replay`
- 回放服务：`backend/app/services/t_replay.py`
- 矩阵回放加日志：`backend/app/services/t_strategy_lab.py`（`replay_day(..., log=列表)`，
  `Features` 增 `times`）

## 二、两种口径（页面顶部按钮切换）

| 模式 | 信号来源 | 执行模型 | 与谁同源 |
|---|---|---|---|
| 策略族（默认 BOLL回归） | P1-1 的 16 套策略 `STRATEGIES` | `t_strategy_lab.replay_day`：底仓 10 万 / T 仓 2 万 / 先卖后买 / 每日最多 3 轮 / 动量型 T+1 阻断 | 个股弹窗「做T策略回测」矩阵 |
| A档信号 | `/api/intraday/t-signals` 同一套 `compute_t_signals` | `t_replay.simulate`：真实账户（允许先买后卖、卖出不超可卖、收盘净卖出强制回补=尾盘平T、净买入记隔夜持仓） | 分时图上的做T标记 |

关键取舍：**策略族模式直接调用 `replay_day` 并输出流水**，不再另写一套模拟，避免
「剧场数字 ≠ 矩阵数字」。`replay_day` 只增加了可选 `log` 参数，计算逻辑未动。

A 档默认阈值（base 2.0 × 波动/市场/竞价系数）在免费源样本下常落 1.4%–3.8%，而 11 票 5 日
日内相对 VWAP 最大偏离中位仅 -1.15% / +1.46%，故 A 档几乎恒空。回放侧为此提供
`base_pct` 覆盖 + 「自动灵敏度」：先按配置算，信号 <2 时依次试 0.2/0.3/…/2.0%，取第一个
≥2 个信号的阈值，并在 `signal_meta.base_pct_used` / `auto_tuned` 标明。**该覆盖只作用于
回放，不写配置、不改线上信号。**

## 三、接口

```
GET /api/intraday/t-replay
  symbol=002121.SZ        必填
  trade_date=2026-12-01   可选，缺省取「该标的」最近有分钟数据的交易日
  mode=strategy|a_grade   默认 a_grade
  strategy_id=boll        仅 strategy 模式
  base_pct=0.2            仅 a_grade，范围 0.05–10.0
```

返回：`bars`（time/price/avg/vol）、`signals`、`signal_meta`、`trades`、`summary`、
`strategies`、`cost`、`coverage`（可用交易日 + 11 票池）。纯只读、不触发实时拉取；
进程内 300s 缓存（最多 64 条），策略模式单次约 0.02–0.13s。

`trades[]` 字段：`time / action(buy|sell|blocked) / leg(open|close|signal) / label / price /
qty / amount / fee / cash / realized / round_pnl / position`。
`realized` = 累计已平轮盈亏（不是账户现金）；`round_pnl` = 本轮净盈亏（已扣双边费用）。
`summary`：`rounds / wins / win_rate / net_pnl / net_bp / gross / fees / max_dd_pct /
blocked_t1 / overnight_shares`，回撤只按「做T超额权益」（已平轮盈亏 + 未平腿浮盈浮亏，
不含底仓浮亏）。

## 四、实测（2026-12-02，本地分钟分区）

| 标的/日 | 模式 | 信号 | 成交 | 轮次 | 净收益 | 费用 |
|---|---|---|---|---|---|---|
| 002121.SZ 12-01 | BOLL | 23 | 6 | 3（3 胜） | +17.58bp（+176 元） | 60.30 |
| 002121.SZ 12-01 | 网格 | 221 | 0 | 0 | 0 | 0（信号均不满足先卖条件） |
| 600737.SH 12-01 | BOLL | 18 | 2 | 1（负） | -5.57bp | 20.09 |
| 002121.SZ 11-25 | A档（0.2%） | 2 | 2 | 1 | +42.82bp | — |
| 600737.SH 12-01 | A档（0.2%） | 4 | 3 | 1 负 + 1 未平 | -49.95bp（回撤 -0.68%） | 25.44 |

浏览器验收（管理员登录态）已确认：播放推进、倍速、进度条、日志按时间逐笔出现、
图与日志条数一致（6/6 笔）、切标的/切日/切模式均重新拉取。

## 五、可见范围

回放剧场当前只在管理员界面展示，三层收口：

1. 左侧导航：非管理员不渲染「回放剧场」项（`Layout.tsx` 与 `/data` 同款过滤）。
2. 页面守卫：`TReplay.tsx` 读 `/api/accounts/me`，非 `admin` 显示「无管理员权限」并可返回看板。
3. 接口：`GET /api/intraday/t-replay` 依赖 `admin_users.require_admin`，非管理员 403、未登录 401。

默认交易日按**该标的自身**最近分区取，不用全局最新分区——盘中实时拉取会在当天生成只含
自选的 `date=当天` 分区，用全局最新会把多数标的误判为「无分钟数据」。

### 普通用户的「分时」只读化（2026-12-02）

分时图本身对所有登录用户开放（读 `GET /api/kline/minute`），但分钟数据的**补齐/落库**是全局写操作，
受 `main.py` 的 `_ADMIN_ONLY_WRITE_PREFIXES`（`/api/kline/sync`）保护，普通用户点击「获取/补齐」
会拿到 403「该功能仅管理员可操作, 数据由管理员统一维护」。

处理方式（前端 `useIsAdmin` + 两个分时组件）：

- 非管理员不再自动触发 `sync_minute_single`，也不显示「获取近 N 日 / 重试补齐 / 确定获取」按钮；
- 没有本地分区时显示「分钟数据由管理员统一维护，当前仅展示已落库部分」，不弹 403；
- 管理员行为不变（自动补齐、手动补齐、覆盖条都保留）。

这样普通用户能看到管理员已落库的分钟数据（含 Step 2.5c 每日预热的 11 票池），但不会误触写操作。

## 六、数据边界

- 分钟分区当前 23 个交易日（2026-10-28 → 12-01），免费源只回补近 5 交易日，**缺分区
  不回退最近分区**，页面显式提示「该标的当日没有本地分钟分区」。
- 每日盘后 Step 2.5c（`minute_lab_preheat`）固定 11 票累积，预计 2026-12-09 达 10 日、
  12-17 达 18 日；样本到 60 日再谈策略结论（规划第 201 行）。
- 分钟 `volume` 单位为手，VWAP 走 `amount/(volume*100)`（自适应单位探测，`meta.vwap_unit_factor`）。

## 七、遗留

1. P1-1 矩阵的「动量型 100% 阻断」在真实账户（有底仓可先买后卖）下并不成立，矩阵口径偏严；
   P1-2 的 A 档模式已暴露该差异，是否修正矩阵口径待定。
2. A 档线上默认阈值未校准，需先回测再改；当前只靠回放侧自动灵敏度兜底。
3. `StockMultiDayIntradayChart` 正常分支未挂 `TStrategyLabRow`（只在空态挂），与 P1-1 验收
   截图的呈现不一致，待核。

## 八、验证命令

```bash
# 接口（需登录态，浏览器同源直接打开）
https://beta.lazhuzai.com/api/intraday/t-replay?symbol=002121.SZ&trade_date=2026-12-01&mode=strategy&strategy_id=boll

# 容器内单测回放
docker exec -i -w /app tsp /app/.venv/bin/python - <<'PY'
import datetime as dt
from app.tickflow.repository import DataStore, KlineRepository
from app.services import t_replay
store = DataStore(); repo = KlineRepository(store)
r = t_replay.build_replay(repo, store.data_dir, "002121.SZ", dt.date(2026, 12, 1),
                         mode="strategy", strategy_id="boll")
print(r["summary"]); print(len(r["trades"]))
PY
```
