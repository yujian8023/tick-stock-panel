# 运营看板 v2：活跃口径修正 + 内测漏斗

管理员后台「运营看板」从「四个累计数字」升级为可判断内测质量的看板：修正活跃度口径，补邀请码漏斗、功能使用、沉默名单、30 天趋势，并加入行情时效。

## 背景

旧看板只统计 `sessions.created_at` 作为「7 日活跃」，而会话 cookie 有效期 30 天。用户登录一次后长期挂着用，却不会被计为活跃。实测正式库 15 个用户，旧口径 7 日活跃只有 2 人，按最后一次会话回填后是 10 人——严重低估。

## 口径定义

| 指标 | 口径 | 说明 |
|---|---|---|
| 近 7 天活跃 | `users.last_active_at >= now-7d` | 中间件每次已登录请求触发，进程内 10 分钟节流后才写库 |
| 每日登录用户 | `sessions.created_at` 按天去重 | 仅表示「重新登录」，用于趋势曲线，不代表活跃 |
| 邀请码漏斗 | 生成 → 使用 → 注册 → 7 日激活 | 只统计邀请码库；旧共享母码无法追溯来源，不计入 |
| 功能使用 | 私有目录是否有真实文件 | 模拟盘 / 回测 / 监控 / AI 报告 / 自定义信号；空目录、`[]` 视为未使用 |
| 沉默用户 | 注册满 3 天且近 7 天无访问 | 含「从未访问」，列表最多展示 50 条 |
| 配额 | 分母只汇总 `limit>0` 的启用用户 | 无限额 `-1` 与封禁账号不计入 |
| 行情时效 | `enriched` 日线最新日期 | 缓存为空时回退 DuckDB；滞后按交易日（跳过周末） |

## 改动

后端：

- `user_store.py`
  - `users` 表新增 `last_active_at`（迁移时用最后一次会话时间回填）；
  - `touch_last_active(uid)`：进程内 10 分钟节流，避免每请求写库；
  - `count_active_users(days)` 改用 `last_active_at`；
  - 新增 `daily_activity(days)` 输出每日注册 / 登录去重；
  - `public_user` 暴露 `last_active_at`。
- `main.py`：会话校验通过后调用 `touch_last_active`。
- `admin_users.py::ops_summary` 扩展返回：
  - `active {d1,d7,d30}`、`quota_usage.users_with_quota`；
  - `invite_funnel`、`feature_usage`、`silent_users`、`overdue_pro`；
  - `daily[30]`、`freshness {latest_bar_date, lag_days, lag_trading_days}`、`generated_at`。

前端：

- 用户表新增「最近活跃」列，筛选条新增「近 7 天活跃 / 沉默」快捷筛选。
- 看板：数据截至时间与刷新、活跃卡片点击下钻、30 天双趋势柱、邀请码漏斗、功能使用进度、沉默名单、到期行内「续 30 天」、过期未降级提示、行情时效。

## 验证

- 正式库迁移：`last_active_at` 列存在，历史值按会话回填；用户 1 的 `last_active_at` 在部署后随访问刷新，证明中间件埋点生效。
- 函数级：`ops_summary` 在正式库返回完整结构（total 15 / pro_ratio 30.8% / active d7=3 / silent 11 / funnel 0 起步 / daily 30 行）。
- 功能使用：`_feature_flags(2)` 识别到模拟盘、监控、AI；用户 1 的 `paper` 目录只有空壳目录，正确判为未使用。
- 行情时效：`enriched_latest_date()` 冷启动为 None，回退 DuckDB 得到 `2026-11-27`，交易日滞后 2 天。
- 部署后：`/api/admin/ops/summary` 未登录 `401`，公网 `https://beta.lazhuzai.com/admin/users` `200`；`tsc` 与前端构建通过。

## 已知限制

- 沉默名单包含 `test_*` 测试账号，内测期未做账号过滤；需要时可加排除规则。
- 邀请码漏斗从 0 起步（邀请码库刚上线），旧共享码带来的注册无法归因。
- 行情滞后按交易日跳过周末，未扣除法定节假日，长假后会偏高。
- 看板的最终视觉需管理员登录确认（自动化只覆盖接口、类型与构建）。
