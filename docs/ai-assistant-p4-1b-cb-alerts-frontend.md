# P4-1b 可转债条款风险提醒（前端最小入口）

> 2026-12-16。复用 P4-1a 已上线的提醒设置与分发接口，补齐用户可见入口。默认关闭；只推强赎/下修实施；不新增外部推送通道。

## 1. 交付内容

| 位置 | 改动 |
| --- | --- |
| 设置页 → 实时监控 | “转债条款提醒”卡片：开关、回看窗口、已见事件数、上次运行时间、说明与事件中心链接 |
| 条款事件中心页头 | “开启提醒 / 提醒已开”按钮，直接读写提醒设置 |
| 监控中心 | 新增“转债条款”来源筛选、`cb_event` 来源标签，转债代码/名称不再进入个股日 K 弹窗 |
| 告警 Toast | `cb_event` 显示“转债条款”标签，点击跳转条款事件中心 |
| API 客户端 | `CbAlertSettings` 类型、`cbAlertSettings()`、`updateCbAlertSettings()`、`QK.cbAlertSettings` |

## 2. 设计选择

### 2.1 设置卡片放在“实时监控”Tab

放在 `settings/Monitoring.tsx`，不是 `settings/AI.tsx`。原因是 AI 设置 Tab 为 `adminOnly`，普通用户看不到；实时监控 Tab 对所有登录用户可见，适合作为提醒开关入口。

卡片锚点 `#cb-alerts`，包含：

- `ToggleRow`：开启/关闭条款风险提醒；
- 三个只读状态：回看窗口（7 天）、已见事件数、上次运行时间；
- 说明：首次开启以当前 7 天事件为基线，不补推历史；断跑超过 3 天重置基线；
- 跳转链接：`/convertible-bond/events`。

### 2.2 事件中心页头开关

`ConvertibleBondEvents.tsx` 在 `PageHeader` 右侧增加按钮：

- 未开启：`BellOff` + “开启提醒”；
- 已开启：`Bell` + “提醒已开”；
- 加载、读取失败或请求中禁用；
- 成功后写入 `QK.cbAlertSettings` 缓存并 toast；
- 顶部说明条补充“条款提醒默认关闭，点右上角开启后只推强赎/下修实施”。

### 2.3 监控中心来源筛选与展示

`Monitor.tsx`：

- `TYPE_LABEL` 增加 `cb_event: 转债条款`；
- 过滤 state 与过滤按钮增加 `cb_event`；
- `SOURCE_BADGE_STYLE` 增加 teal 配色；
- 转债事件的代码/名称使用普通文本，不套 `handlePreviewEvent`，避免把 6 位转债代码送进股票日 K 弹窗；
- 来源 badge 对 `cb_event` 固定显示“转债条款”，不受 `rule_name` 影响。

### 2.4 Toast 跳转

`AlertToast.tsx`：

- `SOURCE_BADGE` 增加 `cb_event` → “转债条款”；
- 点击转债条款 toast 跳 `/convertible-bond/events`；
- 其他来源保持跳 `/monitor`。

## 3. API 与类型

```ts
export interface CbAlertSettings {
  enabled: boolean
  types: Array<'redeem' | 'downward_actual'>
  max_per_run: number
  window_days: number
  seen_count: number
  enabled_at: string | null
  last_run_at: string | null
}

api.cbAlertSettings()
api.updateCbAlertSettings(enabled)
QK.cbAlertSettings = ['cb-alert-settings']
```

写入成功后统一 `setQueryData(QK.cbAlertSettings, data)`，设置页与事件中心共享同一缓存。

## 4. 验证

### 构建

```bash
cd frontend
npm run build
```

`tsc -b && vite build` 通过（12.86s），有既有大 chunk 警告，无类型错误。

### 部署

```bash
cd frontend
docker cp dist/. tsp:/app/static/
```

无需重启容器；外网 `https://beta.lazhuzai.com` 静态资源返回 200。

### 浏览器验收（测试账号 `p0test`，free）

| 场景 | 结果 |
| --- | --- |
| 事件中心初始状态 | 按钮“开启提醒”，说明条含“条款提醒默认关闭” |
| 点击开启 | 按钮变“提醒已开”，出现“条款提醒已开启” toast |
| 对应 API | `GET /api/convertible-bond/alert-settings` → `enabled=true`、`seen_count=18` |
| 设置页卡片 | “已开启”，已见事件 18，上次运行 `2026-12-16 23:07` |
| 从设置页关闭 | 卡片变“默认关闭”、说明变“已关闭”，API 回 `enabled=false` |
| 监控中心筛选 | 出现“转债条款”按钮，选中后显示测试告警 |
| 来源标签 | 行内 badge 为 teal“转债条款” |
| 转债代码交互 | 代码/名称为普通 `span`，所在行无个股预览按钮 |
| 测试告警清理 | 告警文件清空，`GET /api/alerts?source=cb_event` 返回空 |

后端回归：

```bash
docker exec tsp sh -lc "cd /app && /app/.venv/bin/python -m pytest \
  tests/test_convertible_bond_alerts.py tests/test_convertible_bond_events.py -q"
```

结果：**9 passed**。

### 未直接覆盖

- 未通过真实公告调度注入 SSE 来触发转债条款 toast；`AlertToast` 的 `cb_event` 标签与跳转分支已通过构建和源码检查，真实 SSE 路径仍建议在下一次公告增量后观察一次。
- 截图工具在本次浏览器会话返回空白画面，页面内容改用 DOM 文本与元素结构验收；不影响构建与接口验证。

## 5. 使用与边界

- 默认关闭，用户手动开启；不新增飞书/邮件/短信等外部通道。
- 只推强赎 `redeem` 和下修实施 `downward_actual`；下修提议、回售只在事件中心展示。
- 每事件只推一次，单轮最多 5 条；超过合并 digest。
- 首次开启建基线，不补推历史；断跑超过 3 天重置基线。
- 告警落盘与 SSE 均按 `uid` 隔离。
- 转债事件行不使用个股预览入口；如需查看个券详情，从事件中心公告链接或转债页面进入。
