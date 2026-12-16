# P4-1b 条款事件中心转债预览入口

> 2026-12-16。条款事件表的转债名称/代码变为可点击，复用双低页 `BondPreviewDialog` 打开日 K / 分时，并可在事件窗口内左右切券。仅前端改动，不新增接口。

## 1. 交互

| 入口 | 行为 |
| --- | --- |
| 事件表“转债”单元格 | 名称和代码整块可点，hover 高亮；`title` 为“打开转债预览（日K / 分时）” |
| 转债预览弹窗 | 复用 `BondPreviewDialog`，展示日 K、分时、正股入口；左右箭头按事件窗口内去重后的转债切换 |
| 弹窗上下文 | 顶栏下新增一行 `条款事件 · 事件类型 · 事件日 · 状态`，切券时同步更新为对应转债的事件 |
| 正股入口 | 点击“正股 xxxxxx”关闭转债弹窗并打开 `StockPreviewDialog`，不改变事件表筛选 |

## 2. 实现

### 2.1 事件数据适配

`CbEventItem` 只有 `code`、`name`、`stock_code` 和事件字段，没有双低快照。新增 `toBondPreviewRow(ev)` 转成 `CbDualLowRow`：

- 保留 `code`、`name`、`stock_code`；
- `price`、`premium_rt`、`convert_price`、`dblow`、`rating`、`curr_iss_amt` 等快照字段填 `null`；
- `rank: 0`、`stale: false`。

弹窗顶部的最新价和涨跌幅来自日 K 最新两根 bar，因此事件入口仍能显示价格，不依赖双低快照。

### 2.2 弹窗上下文与估值条

`BondPreviewDialog`：

- `BondPreviewProps` 新增可选 `note?: string`，渲染在顶栏与估值条之间；
- 新增 `hasValuation` 判断：12 项估值/条款字段任一非空且非 0 时才渲染估值条。事件入口没有快照，估值条隐藏，避免整行“—”；
- 双低页原有完整快照仍照常显示估值条。

### 2.3 切券

`ConvertibleBondEvents.tsx` 用 `useMemo` 按 `items` 的 `code` 去重生成 `bondNavList`，保留当前筛选窗口首次出现顺序。`onNavigate` 收到目标 row 后，从 `items` 反查同代码事件并更新 `note`，保证切到不同事件类型时上下文不串。

## 3. 验证

- `npm run build` 通过，`docker cp dist/. tsp:/app/static/` 部署，无需重启。
- 浏览器 `https://beta.lazhuzai.com/convertible-bond/events`，`p0test` 免费账号：
  - 点击“丰山转债 / 113649”打开弹窗，标题 `丰山转债 转债详情`，显示 `117.401 / -3.62%`、`1 / 57`、`条款事件 · 下修实施 · 2026-12-17 · 待生效`、日 K 400 根与 `正股 603810`；
  - 无快照时估值条不渲染；
  - 点“下一只”切到“明新转债”，标题与价格更新，note 变为 `条款事件 · 下修实施 · 2026-12-16 · 已实施`；
  - 点“正股 603466”打开个股预览，转债弹窗关闭。

## 4. 已知边界

- 事件入口不显示双低/溢价率/转股价等快照指标；这些字段只在双低榜单入口有。
- 切券顺序跟随当前事件窗口和筛选，不是全市场转债顺序。
- 正股弹窗未接入左右切正股；从事件表一次只打开一只正股。
