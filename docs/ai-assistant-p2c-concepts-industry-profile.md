# P2-C 概念实体与行业画像

> 规划见 [`docs/ai-assistant-v2-plan.md`](ai-assistant-v2-plan.md)。P2-B 已把股票、指数、行业、转债四类实体和静态关系收口到注册表；本阶段补上「概念」这一层，让助手能回答「这个概念有哪些龙头、成交占比多少、关联哪些行业和转债」，并把行业画像从「只有拥挤度」扩到「行业↔概念↔转债」。

## 1. 范围

| 交付 | 内容 |
| --- | --- |
| 概念数据源 | 验证并落地可稳定采集的「股票→概念板块」全量快照 |
| 注册表扩展 | 新增概念实体、概念别名、`stock belongs_to_concept concept` 关系；版本 `p2c-v1` |
| 概念画像 | 概念成交额占全 A 比、成员数、涨跌中位数、近 5 日收益、龙头、行业重叠 |
| 行业画像 | 行业内概念覆盖 Top8、行业成员对应转债 Top8 |
| 关系链 | 概念→成分股→转债、个股→概念、转债→正股→概念 |
| 工具 | 仍复用 `get_entity_relations`，新增 `entity_type=concept` 与三组新关系，不新增工具 |

约束：

- 概念只作为关系维度，不替代市场指标页的同花顺行业口径；回答必须区分「概念占比」和「行业占比」。
- 概念成员可以重叠，不能把概念成交占比当成行业集中度。
- 东财概念快照缺失时才回退已停更的同花顺概念表，并在 `source` 里明确标注。
- 注册表仍是平台共享只读知识库，不按用户分区。

## 2. 数据源验证

结论：**东财数据中心报表可用，原 clist 板块接口和新浪概念口径都不可作为主源。**

| 候选源 | 验证结果 | 结论 |
| --- | --- | --- |
| 同花顺 `shy313.com` 概念导出 | SSL 证书过期；`-k` 后 HTTP 410，提示「接口已迁移」 | 废弃 |
| 本地 `ext_gn_ths/part.parquet` | 5579 股票、384 概念、70132 关系，最后更新 2026-10-06 | 仅兜底 |
| 东财 `push2.eastmoney.com` 板块列表/成分 | 首轮 38.9s 抓 510/576 板块后被限流；随后单板块、`pz=10` 都空响应，出口 IP 被临时封禁 | 不可用 |
| 东财 `pushguest/push2delay/push2his`、HTTP/2、`ut`/referer/cookie、多 CDN IP | 均失败；`ulist.np/get` 的 `f129` 是数值；`slist/get` 返回 rc=102 | 不可用 |
| 东财个股 `stock/get?fields=f129` | 单只可用，约 30 次后封禁，无法逐股 5660 只 | 不可用 |
| 新浪概念清单 | 344 个概念，缺人形机器人/智算/算力/可控核聚变/深海科技/低空经济，仍含恒大概念/朝鲜改革 | 口径过旧，仅备用 |
| 东财数据中心 `RPT_F10_CORETHEME_BOARDTYPE` | `pageSize=1000` 共 112 页、111330 行，约 20s 抓完；576 个概念板块全部有成员 | **采用** |

采用的接口：

```
https://datacenter-web.eastmoney.com/api/data/v1/get
  ?reportName=RPT_F10_CORETHEME_BOARDTYPE
  &columns=ALL&pageNumber=1&pageSize=1000
  &sortColumns=SECURITY_CODE&sortTypes=1
```

字段：`SECUCODE / SECURITY_CODE / SECURITY_NAME_ABBR / BOARD_CODE / BOARD_NAME / SELECTED_BOARD_REASON / IS_PRECISE / BOARD_RANK / NEW_BOARD_CODE / DERIVE_BOARD_CODE / BOARD_TYPE / BOARD_LEVEL`。

`BOARD_TYPE="行业"` 是行业板块，`BOARD_TYPE=null` 是概念/地域/风格。`filter=(BOARD_TYPE="概念")` 返回空，`filter=(BOARD_TYPE=null)` 语法报错，因此用概念板块清单 `boards.parquet` 的 576 个 `BKxxxx` 过滤 `NEW_BOARD_CODE`，得到纯概念关系。

新增 `scripts/pull_concept_em_datacenter.py`：

- 参数：`--data-dir`、`--workers`（默认 4）、`--rate`（默认 5/s）、`--page-size`（默认 1000）、`--max-pages`（调试用）。
- 输出：`part.parquet`（全部概念板块都有成员才写正式文件）、`part.partial.parquet`（有缺口）、`meta.json`。
- `meta.json` 记录 `source / fetched_at / elapsed_sec / pages / rows / matched_rows / boards / boards_with_members / stocks / concepts / relations / complete / missing_boards`。

本次全量结果：

| 项 | 值 |
| --- | --- |
| 抓取耗时 | 20.0s（112 页） |
| 原始行 | 111330 |
| 命中概念关系 | 88235 |
| 概念板块 | 576（全部有成员） |
| 股票 | 5666 |
| 完整性 | `complete=true`，`missing_boards=[]` |

关键概念核对：人形机器人 347 只（板块清单写 352）、智算中心（AIDC）185 只、算力概念 253 只、固态电池 233 只。

## 3. 注册表扩展

`backend/app/custom/assistant/entity_registry.py`：

- `REGISTRY_VERSION="p2c-v1"`，指纹加入 `ext_gn_em/part.parquet`、`ext_gn_ths/part.parquet`，概念数据更新会触发重建。
- 概念优先读 `ext_gn_em`，缺失回退 `ext_gn_ths`；解析分号分隔的 `所属概念`。
- 概念实体 ID `concept:<名称>`，payload 记 `member_count` 与 `is_broad`（成员数 ≥1000 视为宽泛）。
- 别名：概念原名；另造「名称+概念」「名称+板块」后缀，若同名概念已存在则不造，避免把两个真实概念混成一个，例如「机器人」与「机器人概念」。
- 关系：`stock belongs_to_concept concept`，payload 记 `source / member_count`。

重建结果（`entity_registry.db`）：

| 项 | 值 |
| --- | --- |
| 文件大小 | 33MB |
| 实体总数 | 8457 |
| 股票 / 概念 / 指数 / 行业 / 转债 | 6036 / 576 / 599 / 176 / 1070 |
| 别名 | 23946 |
| 关系总数 | 97874 |
| `belongs_to_concept` | 88235 |
| `belongs_to_industry` | 5951 |
| `belongs_to_industry_alt` | 2618 |
| `has_underlying_stock` | 1070 |
| 指纹 | `aad8e8922ce3b4f5` |
| `built_at` | `2026-12-15T13:57:57+00:00` |
| `as_of` | `2026-12-15` |

说明：概念实体数 576 与快照 `concepts=576` 一致；股票实体 6036 大于概念快照 5666，因为股票实体还包括没有概念归属的行情标的。

## 4. 概念与行业画像

`backend/app/custom/assistant/tools.py`：

| 函数 | 作用 | 口径 |
| --- | --- | --- |
| `_concept_map` | 读概念快照，返回股票→概念、概念→股票、meta | 东财优先；`complete` 只在 `meta.json` 无失败板块时为 true |
| `_concept_crowding` | 概念成交占比、成员覆盖、涨跌中位数、近 5 日、龙头、行业重叠 | 成交额取 `kline_daily_enriched` 最新交易日；`share_pct` 是成员成交额占全 A；缓存 1800s |
| `_industry_concepts` | 行业成员覆盖的概念 Top8 | 按覆盖数量排序，宽泛概念仍会出现，需结合成员数判断 |
| `_industry_related_cb` | 行业成员正股对应转债 Top8 | 按 `curr_iss_amt` 降序；同一正股多只转债分别列出 |
| `_concept_related_cb` | 概念成员正股对应转债 | 按 `curr_iss_amt` 降序，最多 20 条；用于概念→成分股→转债 |
| `_stock_concepts` | 个股所属概念 | 按概念成员数升序，具体主题优先、宽泛标签靠后 |

`get_entity_relations` 扩展：

- `entity_type` 接受 `concept`，中文别名 `概念 / 题材 / 板块`。
- 概念分支返回：`concept_crowding`、`top_members`、`related_industries`、`related_convertible_bonds`。
- 股票分支新增：`belongs_to_concept`。
- 转债分支新增：`underlying_belongs_to_concept`（正股所属概念）。
- 行业分支新增：`related_concepts`、`related_convertible_bonds`。
- `limit` 由 `_clamp(..., 1, 20, 8)` 控制；概念转债满额 20 条时会截断，回答需说明还有更小规模转债可能未列出。

`backend/app/custom/assistant/prompt.py` 增加跨菜单说明：

- 概念成交占比的分母是全 A 成交额，不是概念板块内成交额。
- 概念分类与行业分类是两张表，概念内行业重叠只解释成员构成，不能当行业集中度。
- 概念快照 `source.complete=false` 时必须说明不完整。
- 概念成员可重叠，不能把成员数相加当市场规模。

## 5. 测试与验收

容器内测试：

```
docker exec tsp bash -c '/app/.venv/bin/python -m pytest /app/tests/test_assistant_*.py -q'
# 116 passed
```

`tests/test_assistant_entity_registry.py` 新增断言：

- 概念实体、别名、`belongs_to_concept` 关系存在。
- 概念「半导体」查询返回 `related_convertible_bonds`，首只转债代码为 `113712`。
- 概念快照缺失时回退逻辑不误报完整。

浏览器验收（测试账号 `p0test@lazhuzai.com`，临时 Pro）：

问题一：「人形机器人概念有哪些龙头、成交占比多少、关联哪些行业和转债？」

- 347 只成分，当日成交 1575.92 亿，占全 A 11.58%，涨跌中位数 +1.08%，近 5 日 +2.42%。
- 龙头：五洲新春 56.89 亿、兆易创新 50.28 亿、瑞芯微 41.89 亿、摩尔线程 34.79 亿、美的集团 30.08 亿等。
- 行业：汽车零部件 58 只占 15.79%、通用设备 38 只占 12.44%、半导体 17 只占 11.08%、自动化设备 29 只占 10.00%。
- 当时概念→转债关系尚未挂载，回答只给了行业层级转债；随后补 `_concept_related_cb`。

问题二（补链路后新对话）：「人形机器人概念里，哪些成分股有存续可转债？列出转债和正股。」

- 返回 20 条概念关联转债，按剩余规模降序：冠宇转债 30.89 亿、伯25转债 28.02 亿、万凯转债 19.64 亿、中鼎转03 19.20 亿、艾为转债 19.01 亿等。
- 回答明确标注概念快照 `as_of 2026-12-15`、转债库 `cb.db`，并提示 20 条已满额、更小规模转债可能未列出。
- 概念→成分股→转债链路打通；此前「没有概念层级关联转债」的旧回答被替换。

验收口径：

- 概念查询必须同时给成员数、成交占比、`as_of`，不能只给龙头名单。
- 行业画像必须区分东财行业口径与同花顺市场指标页口径。
- 概念转债满额时必须提示截断，不能声称「全部」。
- 缺概念快照或 `complete=false` 时必须说明，不编造成员。

## 6. 已知限制

1. 概念只覆盖 576 个概念板块，不含地域、风格板块；这是有意收窄，避免「融资融券」这类宽泛标签淹没回答。
2. 概念快照 5666 只股票，行情/注册表 6036 只，差额主要是无概念归属或新股；概念查询覆盖率会低于 100%，回答需以 `matched_stock_count / member_count` 说明。
3. 存续过滤只校验摘牌日、到期日、赎回日与剩余规模，不判断是否已进入转股期、是否触发强赎；涉及交易判断仍需 `get_cb_terms`/`get_cb_detail`。
4. 股票分支的 `has_convertible_bond` 仍按正股代码列全部转债，未套用存续过滤；本轮只收口概念/行业两条聚合链路。
5. 概念问答单轮可能触发多次工具调用（实测 10 次、137s），主要来自模型逐只核对龙头；后续可在 prompt 里限制「先概念关系、后个股核对」的轮次。

## 7. 收尾：自动刷新与存续过滤

### 7.1 概念快照按周自动刷新

- 抓取逻辑从脚本收口到 `app/services/concept_sync.py`：`fetch_snapshot` 负责全量抓取与完整性判定，`sync_if_stale` 负责按龄刷新。
- 完整才写正式 `part.parquet` + `meta.json`；不完整只写 `part.partial.parquet` + `meta.partial.json`，**不覆盖旧完整快照**。修掉了原脚本失败也覆盖 `meta.json`、把旧快照误标为不完整的问题。
- 状态落 `ext_data/ext_gn_em/sync_status.json`：`ok/partial/error/skipped/running`，失败保留旧快照。调度为工作日 16:50 `concept_snapshot_weekly`，7 天内跳过；启动日志已确认注册。
- 真实强制刷新验收：24.1s、112 页、576/576 板块、5666 股票、88229 条关系、`status=ok`；快照 `fetched_at=2026-12-15T14:38:01+00:00`。
- 调取工具后注册表按新指纹自动重建：`09ffe22d732dfc90`、实体 8457、关系 97868、`as_of=2026-12-15`。

### 7.2 概念/行业 → 转债存续过滤

- 新增 `_open_cb_db`：优先读 `ctx.data_dir/convertible_bond/cb.db`，测试和多环境不会串到全局库。
- 新增 `_is_active_cb`：`delist_date/maturity_dt/redeem_dt` 任一早于 `as_of` 即非存续；`curr_iss_amt` 缺失或 ≤0 也非存续。
- `_concept_related_cb` 与 `_industry_related_cb` 改为先取全部匹配行、再过滤，返回 `matched_total/active_count/excluded_count`；只列存续券，已摘牌/到期/规模为空不回显。
- 修复点：两条 SQL 原先漏查 `delist_date`，导致 `_is_active_cb` 永远拿到 `None`、过滤失效；补字段后测试转绿。
- 生产验证「半导体概念」：成员 562、匹配转债 109、存续 37、过滤旧券 72；返回通22转债、闻泰转债、韦尔转债等，`as_of=2026-12-15`。
- 测试：`test_concept_sync.py` 4 项 + 助手测试 117 项，共 121 passed；新增 `test_concept_cb_excludes_delisted` 覆盖已摘牌券排除。

## 8. 下一步

1. 把概念抓取接入盘后管道，失败保留旧快照并写健康状态；不建议每天全量，按周或按成分变化触发。
2. 给概念关系加 `complete/missing_boards` 到工具返回顶层，前端可直接显示「快照不完整」。
3. 概念→转债增加存续状态过滤（强赎公告、转股期、剩余规模下限），避免把老券当可交易标的。
4. 用概念成交占比与行业拥挤度做「概念拥挤 vs 行业拥挤」对比卡，为 P3 套利雷达提供候选。
