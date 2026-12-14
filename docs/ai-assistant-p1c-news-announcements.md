# AI 助手 P1-C：消息面与公告，及「公告 → 个股 → 行业」关联

## 1. 这轮解决什么

消息面页面已经有市场快讯、个股新闻、公告三个分区，但助手此前只能回答行情和策略，用户问「今天有什么消息」「600519 最近有什么公告」「这条公告影响哪些板块」时只能让用户回页面自己看。

P1-C 把三个公开资讯入口接成工具，并补一个 Pro 能力位的跨菜单工具：从一条个股公告出发，关联个股快照、所属行业、行业成员、同行样例和行业生命周期阶段，让助手能回答「公告 → 个股 → 行业」这一层关系。

边界保持只读：公告工具只返回标题、时间和原文链接，不返回正文；行业阶段只做成分股等权合成事实，不自动判断利好利空。

## 2. 工具

| 工具 | 能力位 | 免费上限 | Pro 上限 | 数据与口径 |
| --- | --- | --- | --- | --- |
| `get_news_flash` | `news_read` | 30 条 | 120 条 | 东财 7x24、财联社、新浪 7x24、同花顺四源并发；支持 `sources`、`keyword`、`symbol` 本地过滤 |
| `get_stock_news` | `news_read` | 10 条 | 50 条 | 东财个股新闻；`600519` 与 `600519.SH` 都接受，统一抽 6 位代码 |
| `get_announcements` | `news_read` | 10 条 | 50 条 | 东财公告；只返回标题、时间、原文链接，不返回正文 |
| `get_announcement_impact` | `cross_domain` | 不可用 | 公告最多 30 条 | 公告清单 + 个股快照 + 所属行业/成员/同行 + 行业生命周期阶段 |

公共返回结构：

- 快讯：`as_of`、`returned`、`total_before_filter`、`items`、`sources`、过滤条件。条目字段压缩为 `id/time/title(≤120 字)/content(≤180 字)/source/kind/level/url/symbols(≤5)`。
- 个股新闻/公告：`symbol`、`name`、`returned`、`items`、`sources`、`as_of`。
- 公告影响：`symbol/code/name/as_of/quote/announcements/industry/sector/industry_as_of/note`。行业源优先同花顺 `ext_hy_ths`，东财 `ext_hy_em` 兜底；生命周期 `lookback=60`、`event_days=20`。

## 3. 提示词与快捷指令

`prompt.py` 增加消息面策略：

- 市场快讯用 `get_news_flash`，可按关键词或证券代码过滤。
- 个股新闻用 `get_stock_news`，公告用 `get_announcements`。
- 问「这条公告影响哪些板块」或公告→个股→行业关系时用 `get_announcement_impact`（Pro）。
- 明示公告工具只有标题与链接，不要凭标题编正文；行业阶段是成分股等权事实，不要自动断言利好/利空。

`QUICK_SUGGESTS` 新增 `news-check`，分组「行情与大盘」，标签「今天有什么消息」，提示拉取最近快讯并按重要程度梳理主线、个股和板块。

## 4. 页面上下文

`frontend/src/pages/News.tsx` 上报 `/news`，`page_data` 字段：

`tab`、`limit`、`symbol`、`flash_count`、`flash_sources_ok`、`flash_sources_total`、`stock_news_count`、`announcement_count`、`fetched_at`。

`AssistantLauncher.tsx` 的 `PAGE_LABELS` 新增 `/news` = 消息面。正文仍由工具现查，页面上下文只给分区、标的和规模线索。

## 5. 测试与修复

新增 `backend/tests/test_assistant_news_tools.py`，6 个用例：快讯过滤与来源状态、免费条数上限、个股新闻与公告、公告行业关联、能力位、schema 注册。

浏览器验收时发现一个真实缺陷：`get_announcement_impact` 返回的行业生命周期日期是 polars 的 `date` 对象，进入 SSE JSON 序列化时报 `Object of type date is not JSON serializable`，整轮回答中断。修复为对整个返回载荷执行 `_clean_obj`，并把测试桩改成真实 `date` 对象、追加 `json.dumps` 断言，避免桩数据把问题掩盖。

容器内结果：

```text
P1-C 专项：6 passed
P1-C + P1-A + P1-B + 用户隔离：26 passed
助手全量：61 passed, 1 failed
```

唯一失败仍是既有的 `test_create_signal_strategy_roundtrip`（用例假设 `tmp_path/user_data/custom_signals`，与用户私有目录改造后的实际路径不一致），与 P1-C 无关。

## 6. 真实浏览器验收

在 `https://beta.lazhuzai.com/news` 用内置浏览器完成：

1. 页面上下文：助手正确读到 `tab=flash`、`limit=60`、`flash_count=60`、`flash_sources_ok=4/4`、个股新闻与公告均为 0、角色 admin。
2. 市场快讯：问「今天有什么消息」，调用 `get_news_flash`（60 条与 120 条两次，缓存命中），回答按锂电扩产、国产算力/半导体、强美元与贵金属下跌三条主线整理，并标出个股和板块。
3. 个股新闻/公告：查 600519，返回 3 条新闻与 3 条公告，均为标题、时间、链接，未编造正文。
4. 公告行业影响：修复后重跑，返回酿酒行业（同花顺口径 33 只成分股）、阶段 `ignite`（启动，持续 5 个交易日）、近 3/5 日涨幅、量比、板块成交额，以及古井贡酒、燕京啤酒、青岛啤酒等同行样例。

注意：部署后如果浏览器还停在旧页面，前端内存里仍是旧 bundle，页面上下文不会上报；需要刷新页面再新开对话。这个问题已在验收中确认，不是代码缺陷。

## 7. 部署与影响

- 前端 `npx tsc -b && npm run build` 通过，静态产物已复制到容器 `/app/static`。
- 后端 4 个文件已复制到容器并重启，`/api/health` 200。
- 容器内工具 schema 总数 **36**，4 个新工具均存在。
- 免费账号可查快讯、个股新闻、公告摘要；`get_announcement_impact` 仅 Pro/admin 可用。

## 8. 已知缺口

- 快讯为四源盘后窗口，不是全天完整资讯；回答中已要求模型标注抓取时间与覆盖窗口。
- 公告只到标题级，正文解读仍要打开原文链接。
- 行业阶段不回溯历史成分，不能当成严格的历史回测结论。
