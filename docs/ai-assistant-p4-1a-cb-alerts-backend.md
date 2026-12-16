# P4-1a 可转债条款风险提醒（后端最小闭环）

> 2026-12-16。实现 P4-0 确认的范围：默认关闭、只推强赎/下修实施、每事件一次、单轮最多 5 条、按用户隔离。本块不含前端设置页与监控页筛选，留给 P4-1b。

## 1. 交付内容

- 每用户提醒开关：`GET/PUT /api/convertible-bond/alert-settings`
- 独立状态文件：`data/user_data/users/<uid>/cb_alert_state.json`
- 公告增量后自动分发：18:40/23:10 的 `run_announcements` 成功后调用
- 分发结果写入 `alert_store`，`source=cb_event`
- 在线用户通过 `QuoteService.push_alerts` 按 `uid` 推送；不依赖开放的 `bus.publish("alert")`
- 单测覆盖基线、去重、上限、断跑重置、用户隔离、调度钩子

## 2. 事件口径

只推两类风险：

| 类型 | 文案 | 严重级别 |
| --- | --- | --- |
| `redeem` | `强赎｜名称（代码）状态；摘要` | `critical` |
| `downward_actual` | `下修实施｜名称（代码）状态；摘要` | `warn` |

下修提议、回售不进入推送；仍然只在事件中心展示。机会卡保持为空。

事件身份：

```text
event_type:bond_code:event_date
```

不使用 `notice_date`。同一事件的多轮提示会更新最新公告日，但不应重复推送。

## 3. 状态文件

```json
{
  "version": 1,
  "seen": ["event_type:code:event_date", "..."],
  "last_run_ts": 1797432796,
  "updated_at": "2026-12-16T22:53:16+08:00",
  "enabled_at": "2026-12-16T22:53:08+08:00"
}
```

规则：

- 开启时：以当前 7 天窗口全部事件（含观察项）建基线，首次不补推历史。
- 关闭时：只关 `preferences.cb_alert_enabled`，保留状态。
- 再次开启：重新建基线，不补推关闭期间事件。
- 断跑 ≤ 2 天：按差集补推未见过事件。
- 断跑 > 3 天：重置基线，不补推一周。
- `seen` 最多保留 500 个键。

## 4. 分发流程

```text
公告增量 sync_recent 成功
  → dispatch_all
    → 遍历 users
      → 设置 tenant(uid)
      → 读取 cb_alert_enabled
      → 未开启跳过
      → list_events(days=7) 全量事件
      → 与 seen 求差集
      → 取 tier=risk 且 type in (redeem, downward_actual)
      → ≤5 条逐条；>5 条合并为 digest
      → alert_store.append_many
      → QuoteService.push_alerts（附 uid）
      → 更新 seen / last_run_ts
```

告警字段：

| 字段 | 值 |
| --- | --- |
| `source` | `cb_event` |
| `type` | `redeem` / `downward_actual` / `digest` |
| `rule_id` | `cb_terms` |
| `rule_name` | `转债条款风险提醒` |
| `symbol` / `name` | 转债代码 / 名称 |
| `severity` | 强赎 `critical`，下修实施 `warn` |
| `event_key` | 事件键 |
| `event_date` / `notice_date` | 事件日 / 最新公告日 |
| `announcement_id` / `source_url` | 巨潮公告与 PDF |

## 5. API

### `GET /api/convertible-bond/alert-settings`

返回：

```json
{
  "enabled": false,
  "types": ["redeem", "downward_actual"],
  "max_per_run": 5,
  "window_days": 7,
  "seen_count": 18,
  "enabled_at": "2026-12-16T22:53:08+08:00",
  "last_run_at": "2026-12-16T22:53:39+08:00"
}
```

### `PUT /api/convertible-bond/alert-settings`

请求：

```json
{"enabled": true}
```

开启会先读事件库建基线；事件库不可读返回 503，不把开关置为开启。未登录返回 401。

## 6. 验证

- 单测：`tests/test_convertible_bond_alerts.py` 7 个用例 + 事件分类回归 2 个，共 **9 passed**。
- API：
  - 测试账号 `p0test` 未开启时 `GET` 返回 `enabled=false`、`seen_count=0`；
  - `PUT {"enabled":true}` 返回 `enabled=true`、`seen_count=18`，说明基线已建；
  - 未登录请求返回 401；
  - `PUT {"enabled":false}` 正常关闭。
- 分发：
  - 移除测试账号状态中一个风险事件键后执行单用户分发，返回 `status=pushed, pushed=1`；
  - 落盘 `GET /api/alerts?source=cb_event` 返回 1 条，字段完整；
  - 连续第二次分发返回 `noop`，不重复；
  - 测试告警已按 `ts` 删除，未留在测试账号。
- 全链路：
  - 容器内手动执行 `run_announcements()`：公告 74 条、实际调整 4 条、解析 4 条；
  - 分发摘要 `users=24, checked=24, pushed_users=0, pushed_events=0, errors=0`；
  - 测试账号关闭状态下未产生推送，公告入库不受分发影响。
- 服务重启后 `/health` 200；调度器仍按 18:40/23:10 运行。

## 7. 已知限制

- 前端设置页、事件中心开关入口、监控页“转债条款”筛选尚未实现（P4-1b）。
- 外部通道（飞书/企微/邮件/系统通知）未接。
- 22:00 后是否有必要静默，尚未定；当前 23:10 晚披露仍会入库并推送给已开启用户。
- 开放事件总线 `bus.publish("alert")` 仍没有 uid，P4-1a 未使用它；是否收紧旧通道另议。
- 测试账号当前已关闭提醒；如需验收前端，需要再次开启。

## 8. 变更文件

- `backend/app/services/convertible_bond_alerts.py`（新增）
- `backend/app/services/convertible_bond_scheduler.py`（公告增量后分发；启动注入 QuoteService）
- `backend/app/api/convertible_bond.py`（提醒设置 API）
- `backend/app/main.py`（调度启动传入 `quote_service`）
- `backend/tests/test_convertible_bond_alerts.py`（新增 7 个用例）
