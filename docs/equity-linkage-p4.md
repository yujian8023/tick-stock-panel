# 股权关联 P4：入口串联与助手工具

> 2026-12-19。P3 已交付 `/equity-link` 页面，但只能从左侧菜单进入；助手也还答不了「它和谁是一家」。
> 本文记录 P4：把股权关联接到个股分析页与转债预览弹窗，并新增助手工具 `get_equity_links`。

## 1. 个股分析页入口

`frontend/src/pages/StockAnalysis.tsx` 工具栏在「点位提醒」后加「股权关联」按钮，
跳 `/equity-link?symbol=<当前标的>`，样式与相邻的「加自选」一致（`rounded-btn border border-border bg-elevated/40`）。

是否展示由 `frontend/src/lib/symbols.ts` 新增的 `isStockSymbol()` 决定——按「交易所 + 代码段」双重判断，
避免把指数、ETF、转债也引到一个只能报「没有关系」的页面：

| 交易所 | 股票 | 排除 |
| --- | --- | --- |
| SH | `60x` / `68x` / `90x` | 指数 `000x`、ETF `51x`/`58x`、转债 `11x` |
| SZ | `00x` / `30x` | 指数 `399x`、ETF `15x`/`12x`、转债 `12x` |
| BJ | `8xx` / `4xx` / `92x` | — |

代码段本身重叠的（SH `000` 是指数、SZ `12` 既有 ETF 也有转债）不靠前缀猜，要求 `SH/SZ/BJ` 后缀一起给出。

## 2. 转债预览弹窗入口

`frontend/src/components/BondPreviewDialog.tsx` 工具条在「正股 xxx」按钮后加「股权关联」，
跳 `/equity-link?symbol=<正股代码>.SH/.SZ`，`target="_blank"`——弹窗本身是覆盖层，同标签跳走会丢掉转债上下文。
该组件被双低榜单与条款事件中心复用，所以两处都自动获得入口。

## 3. 助手工具 `get_equity_links`

`backend/app/custom/assistant/tools.py` 新增本地工具，与 `/api/equity/*` 读同一份 `graph.sqlite`，不另外抓取。

参数：

| 参数 | 说明 |
| --- | --- |
| `symbol` | 股票代码（`002179` / `002179.SZ`）或名称；名称经 `_registry_resolve` 解析，歧义时返回 `candidates` |
| `group` | 实控人名称关键字，走 `query_groups`；与 `symbol` 二选一 |
| `limit` | 3–20，默认 10；个股时为关联股票条数，集团时为集团组数 |

返回结构（个股模式）：

```json
{
  "data_gaps": [],
  "period_end": "2026-09-30",
  "note": "关系强度只表示股权关系强弱，不代表涨跌相关性；数据为季度报告期快照，不是当日持仓。",
  "stock": {
    "symbol": "002179.SZ", "name": "中航光电", "industry": "军工电子Ⅱ",
    "controller": [{"name": "中国航空工业集团有限公司", "ratio": null,
                    "relation": "同实控人", "group_size": 21}],
    "peer_total": 48, "strong_total": 20,
    "peer_layers": {"controller": 20, "holder": 28},
    "peers": [{"symbol": "002190.SZ", "name": "成飞集成", "industry": "汽车零部件",
               "relation": "同实控人", "weight": 0.75,
               "evidence": "同一实控人：中国航空工业集团有限公司（集团 21 只）"}],
    "holders_top": [{"rank": 1, "name": "中国航空科技工业股份有限公司", "type": "产业", "ratio": 37.07}]
  }
}
```

设计取舍：

1. **图谱不可用不是异常，是数据缺口**：`graph.sqlite` 缺失、标的既无实控人又无关联，都写进 `data_gaps`，
   让模型如实说「没有数据」，而不是抛错让整轮对话失败。
2. **`holder_rows` 只取十大股东（`board=total`）前 5 位**：十大流通股东对「谁在控制公司」帮助不大，且翻倍占 token。
3. **集团模式每组只列 8 只成员**：`query_groups` 本身每组最多 20 只，20 组 × 20 只就是 400 行，模型读不动。
4. **补齐 `peer_layers`**：`equity_graph.query_symbol` 新增去重后全集的分层计数，
   否则模型只能从「前 10 条」里数，会把「同实控人 20 只」说成 3 只。
5. **带后缀代码不再二次补后缀**：`_stock_symbol_from_code("600519.SH")` 会拼成 `600519.SH.SH`，
   工具里先判 `"." in code` 直接沿用。

接入面：

| 文件 | 改动 |
| --- | --- |
| `app/custom/assistant/roles.py` | `TOOL_CAPABILITIES["get_equity_links"] = CAP_STOCK_RESEARCH`（免费可看，与 `/equity-link` 页面同口径） |
| `app/custom/assistant/prompt.py` | 新增「股权关联」策略段：权重含义、不代表涨跌相关性、必须带 `period_end`、>60 只国资集团只留实控人标签 |
| `app/custom/assistant/tools.py` | `_LOCAL_TOOLS` 注册、`_local_tool_schemas()`、`summarize_tool_result`、`QUICK_SUGGESTS` 增 `equity-links`「它和谁是一家」 |
| `frontend/src/custom/assistant/ui/messages.tsx` | `TOOL_LABELS` 加 `get_equity_links: '查询股权关联'` |

## 4. 验证

| 项 | 方式 | 结果 |
| --- | --- | --- |
| 图谱查询层 | 容器内跑 `test_equity_graph.py`（含新增 `peer_layers` 断言） | 5/5 通过 |
| 助手工具 | 容器内跑 `test_assistant_equity_tools.py`（schema、免费角色放行、个股/集团整形、缺参、无关系、摘要） | 7/7 通过 |
| 真实图谱 | `_get_equity_links({'symbol': '002179.SZ'})` | 中航光电 关联 48 只 · 强关联 20 只 · 报告期 2026-09-30；集团模式「航空工业」命中 1 组 21 只 |
| 工具调度 | `execute_assistant_tool('get_equity_links', ...)` | `ok=true`，能力位 `stock_research`，提示词含「股权关联」段，快捷问题 `equity-links` 已注册 |
| 个股页入口 | 内置浏览器（1111×837 视口）`/stock-analysis?symbol=002179.SZ` | `main` 内出现 `股权关联 → /equity-link?symbol=002179.SZ` |
| 非股票隐藏 | `/stock-analysis?symbol=510300.SH` | 同位置链接数 0 |
| 转债弹窗入口 | 条款事件中心打开「伟22转债」预览 | `[role=dialog]` 内 `股权关联 → /equity-link?symbol=603568.SH`，`target=_blank` |
| 弹窗跳转可用 | 同源 `fetch('/api/equity/linkage?symbol=603568.SH')` | 200，`伟明环保`，实控人「项光明,王素勤,朱善银,朱善玉」18.03%，该股无关联（页面只剩实控人卡，属数据现状） |
| 部署 | `npm run build` → `docker cp dist/. tsp:/app/static/`；后端 4 个 py → `docker cp` + `docker restart tsp` | `/health` ok；无 cookie `/api/equity/stats` 401；`/equity-link` 200 |

## 5. 已知边界

- 转债弹窗只对**有正股**的转债给入口；`stock_code` 为空时不渲染。
- `isStockSymbol()` 只用于入口显隐，不改变 `withExchange()` 对 ETF/转债的既有映射。
- 股权数据仍是季度快照（`period_end`），不是当日持仓；页面与工具都显式标注。
