# AI 助手 P1-D：复盘归档、市场指标，及复盘/环境/指数页上下文

## 1. 这轮解决什么

助手此前能看实时行情、市场环境和指数，但回答不了四类页面里的具体问题：

- 「今天复盘怎么说」——复盘页有归档报告，助手读不到。
- 「市场指标现在什么位置」——市场指标页有 13 个指标和共振读数，助手没有对应工具。
- 「市场环境处于什么阶段、连续几天」——环境页有状态、综合分、四维拆解，助手只拿到部分字段。
- 「主要指数现在什么位置」——指数页有选中标的、区间和日 K，助手没有页面上下文。

P1-D 先盘已有工具，`get_market_overview`、`get_regime`、`get_indices` 已覆盖看板、环境时序和指数行情，因此只补两个真正缺失的工具，其余靠页面上下文和提示词接上。

## 2. 新工具

| 工具 | 能力位 | 免费 | 数据与口径 |
| --- | --- | --- | --- |
| `get_daily_review` | `market_read` | 可用 | 读取用户已归档的 AI 大盘复盘；不触发生成；`max_chars` 300–4000，默认 1200 |
| `get_market_indicators` | `market_read` | 可用 | `market_metrics.build_overview(ctx.data_dir)`；分类 `all/trap/style/trend/flow/crowd`，可按指标 key 或名称过滤，`limit` 1–60 默认 30 |

`get_daily_review`：

- 返回 `found/id/as_of/summary/emotion_score/emotion_label/focus/created_at/content_chars/content_excerpt/truncated/available_dates`。
- 指定 `as_of` 没有归档时明确返回 `found=false`，不静默回退到其他日期；未指定取最新一条。
- 归档服务是 `market_recap_reports.list_reports()`，按 `created_at` 降序，存储上限 20 条。

`get_market_indicators`：

- 返回 `as_of/updated_at/coverage/readout/count/rows/note`。
- 每行只保留 `key/name/category/category_name/value/unit/digits/heat/pct_roll/pct_all/heat_pct/signal/signal_level/as_of/extras/variant_values`，原始 `spark` 数组被剔除，避免单次响应过大。
- 默认按 `abs(heat_pct-50)` 降序，先给最极端分位；显式指定 `metric` 时不重排。
- 分位是近 5 年滚动口径，`pct_all` 以 2005-01-04 起的数据为基数，提示词要求两个口径并列看。

## 3. 提示词与快捷指令

`prompt.py` 增加三组约束：

- 复盘问题先用 `get_daily_review` 读归档。没有归档时明确说未归档，再用 `get_market_overview` 给当日事实，不假装生成过复盘。
- 读复盘原文时区分「原文已有结论」与「补充判断」，摘录被截断时明确标注。
- 市场指标问题先读 readout 与极端分位，再解释具体指标；分位只描述历史位置，不是未来涨跌概率。

`QUICK_SUGGESTS` 新增两条，均属「行情与大盘」：

- `review-check`：标签「今天复盘怎么说」
- `metrics-check`：标签「市场指标什么位置」

## 4. 页面上下文

| 页面 | 路由 | 字段 |
| --- | --- | --- |
| 市场指标 | `/market-indicators` | `as_of`、`category_count`、`metric_count`、`readout_level`、`readout_signal`、`readout_heat`、`readout_cold`、`coverage_rows`、`updated_at` |
| 复盘 | `/review` | `phase`、`as_of`、`has_report`、`report_chars`、`history_count`、`emotion_label`、`focus` |
| 市场环境 | `/regime` | `as_of`、`state`、`state_label`、`score`、`phase`、`streak`、`days`、`range_type` |
| 指数 | `/indices` | `symbol`、`name`、`range_start`、`range_end`、`selected_date`、`change_pct`、`daily_rows` |

`AssistantLauncher.tsx` 的 `PAGE_LABELS` 新增 `/market-indicators` = 市场指标。

两个实现细节：

- `Regime.tsx` 里的 `RangePreset` 可能是对象，直接放进 `page_data` 会把对象当标量，改为只传 `range_type` 字符串。
- `page_data` 最多 12 项，但 prompt 只透传前 8 项。环境页因此按问答价值排序，只保留 8 个字段；`streak` 是前端按最新状态向前数的连续天数，和连板高度 `max_consecutive` 不是同一个东西。

## 5. 测试与修复

新增 `backend/tests/test_assistant_review_tools.py`，5 个用例：

1. 复盘最新一条、正文截断、指定日期不匹配时不回退。
2. 空归档返回 `found=false`。
3. 市场指标分类过滤、指标过滤、无 `spark`、JSON 可序列化。
4. 市场指标空数据。
5. 免费能力位可执行两个工具、schema 已注册。

容器内结果：

```text
P1-D 专项：5 passed
P1-D + P1-A/B/C + 用户隔离：31 passed
助手全量：66 passed, 1 failed
```

唯一失败仍是既有的 `test_create_signal_strategy_roundtrip`，与 P1-D 无关。

浏览器验收发现并修掉一个真实口径错误：环境页最初把 `max_consecutive`（连板高度）当作「连续天数」上报，助手据此回答「连续 6 天」，而页面实际显示「连续 2 天」。改为前端计算 `streak` 后重新构建部署，助手回答恢复为 2 天。

## 6. 真实浏览器验收

在 `https://beta.lazhuzai.com` 完成四页验收：

1. 市场指标页：上下文读到 `category_count=5`、`metric_count=13`、`readout=中性 64/36`、`coverage_rows=5330`、`as_of=2026-12-14`。助手能指出 5330 是记录行数，不是交易日数。
2. 市场指标问答：问「市场指标现在什么位置」，调用 2 个工具，215ms，覆盖成交额、前 5% 集中度、ETF 净申购、前 5 行业成交占比、行业离散度、价值/成长、大盘/小盘、红利/成长，并标注 ETF 净申购数据日期为 12-11。
3. 复盘页：上下文读到 `history_count=6`、`has_report=false`、`emotion_label=偏暖`。问「最近一份已归档的复盘」，调用 `get_daily_review` 10ms，返回 2026-12-08、正文 2904 字、情绪 77/强势，以及 6 个可复盘日期，未编造正文。
4. 市场环境页：上下文读到 `state=偏强`、`score=66`、`phase=修复`、`streak=2`、`days=250`、`range_type=1y`。
5. 指数页：上下文读到上证指数 `000001.SH`、区间 2026-06-14 至 2026-12-14、选中日期 12-14、日 K 124 行、`change_pct≈+0.10%`。

注意：部署后浏览器仍停在旧 bundle 时，页面上下文不会上报；必须刷新页面再新开对话。服务端还会恢复旧会话，新建对话后再验证才准确。

## 7. 部署与影响

- 前端 `npx tsc -b && npm run build` 通过，仅有既有 chunk 体积提示。
- `frontend/dist` 已复制到容器 `/app/static`，后端 `tools.py`、`roles.py`、`prompt.py` 与新测试已复制到 `/app`。
- `docker restart tsp` 后 `/api/health` 200。
- 容器内 `build_tool_schemas()` 总数 **38**，`get_daily_review`、`get_market_indicators` 均存在。
- 两个新工具均为 `market_read`，免费账号可用。

## 8. 已知缺口

- 复盘归档按用户隔离。直接跑容器脚本时没有请求级用户上下文，会返回 `found=false`；真实页面请求里能看到该用户的 6 份归档，验收时以此为准。
- `get_daily_review` 默认只回 1200 字摘录，长报告会被截断；需要完整原文时要显式提高 `max_chars`。
- 环境页四维分数（赚钱/投机/抗跌/趋势）没有进 `page_data`，需要分项时走 `get_regime`。
- 市场指标 `coverage_rows` 是记录行数，不能换算成交易日数。
