# P2-B 实体注册表与关系缓存

> 规划见 [`docs/ai-assistant-v2-plan.md`](ai-assistant-v2-plan.md)。P2-A 已把转债→正股→行业、指数→市场指标两条关系链跑通；本阶段把散落在工具里的名称白名单、行业归属和重复读盘收口成一张持久化注册表，并给动态关系加 `as_of` 缓存。不新增工具。

## 1. 范围

| 交付 | 内容 |
| --- | --- |
| 实体注册表 | 股票 / 指数 / 行业 / 转债四类实体，统一 ID、代码、名称、别名、来源 |
| 静态关系持久化 | 股票→行业（东财主口径、同花顺差异口径）、转债→正股 |
| 动态关系缓存 | 行业拥挤度、指数市场指标、指数相关性，带 `as_of` 与 TTL |
| 名称解析 | `get_entity_relations` 的 `code` 参数可直接传实体名，支持唯一模糊匹配；歧义只返回候选 |
| 读盘优化 | 个股涨跌面板复用调用方已读面板，不再重复扫两个 parquet |

约束：

- 注册表是平台共享的只读知识库，不按用户分区；用户数据仍走租户隔离。
- 关系缓存只缓存「同一 `as_of` 下的计算结果」，不缓存会随用户变化的持仓、信号。
- 不引入图数据库，不新增工具，工具总数保持 40。
- 行业仍保留双口径：关系用东财，市场指标页用同花顺，回答必须分开表述。

## 2. 实现

新增 `backend/app/custom/assistant/entity_registry.py`。

### 2.1 存储

SQLite：`data_dir/ai_assistant/entity_registry.db`。

| 表 | 作用 |
| --- | --- |
| `entities` | `id / type / code / symbol / name / aliases / source / payload / updated_at` |
| `entity_aliases` | `entity_id / alias / norm / alias_type`，`alias_type` 取 `alias / symbol / code / name` |
| `relations` | `from_id / relation / to_id / source / confidence / payload / updated_at` |
| `relation_cache` | `cache_key / payload / as_of / expires_at / updated_at` |
| `registry_meta` | 版本指纹、构建时间、`as_of`、实体数、关系数 |

### 2.2 重建

- 版本常量 `REGISTRY_VERSION = "p2b-v2"`。
- 指纹 = 版本 + 维表与行业表（含 `-wal`）的 mtime/大小 + 最新 K 线分区日期。
- 指纹不一致时在事务内整表重建，避免半新半旧。
- 真实数据构建：`18.2–19.35s`，产出 `8.24MB`。

实体来源：

| 类型 | 来源 |
| --- | --- |
| 股票 | `instruments` + 最新 `kline_daily_enriched` 的 symbol 并集 |
| 指数 | `instruments_index` + `kline_index_daily` + 内置指数别名/名称/相关性短名 |
| 行业 | 东财 `ext_hy_em` 与同花顺 `ext_hy_ths` 行业名并集 |
| 转债 | `convertible_bond/cb.db` 的 `cb_instruments`；正股缺失时补最小股票实体 |

关系来源：

- `stock belongs_to_industry industry`：东财优先；同花顺分类不同时额外写 `belongs_to_industry_alt`，不覆盖主关系。
- `cb has_underlying_stock stock`：来自转债主数据。

真实计数：

| 项 | 数量 |
| --- | --- |
| 实体总数 | 7873 |
| 股票 | 6028 |
| 指数 | 599 |
| 行业 | 176 |
| 转债 | 1070 |
| 别名 | 22194 |
| 关系 | 9639 |
| `belongs_to_industry` | 5951 |
| `belongs_to_industry_alt` | 2618 |
| `has_underlying_stock` | 1070 |

### 2.3 名称解析

`resolve(type, value)` 的优先级：

1. 完整实体 ID（如 `stock:600519.SH`）。
2. 代码 / symbol 精确匹配。
3. 别名精确匹配，别名类型优先级 `alias > symbol > code > name`。
4. 唯一模糊包含匹配。
5. 多条命中返回 `ambiguous=True + candidates`，不猜。

同名指数处理：`000300.SH` 与 `399300.SZ` 都叫「沪深300」。解析时优先内置 alias，把「沪深300」稳定指向 `000300.SH`；`399300.SZ` 仍可用代码精确查询。

### 2.4 缓存

`cache_get / cache_put(namespace, key, as_of, ttl)`：

- 命中时校验 `as_of`，不一致视为未命中；过期记录自动删除。
- 行业拥挤度：TTL `1800s`，key 含行业、`include_members`、`as_of`。
- 指数表现 / 市场指标关系：TTL `1800s`，key 含 symbol、`as_of`。
- 指数前5%集中度相关性：TTL `900s`，key 含 symbol、`as_of`。
- 结果统一带 `cache_hit`；引用数字仍以返回的 `as_of` 为准。

## 3. 工具接入

`tools.py`：

- 删除本地 `_INDEX_ALIASES / _INDEX_NAMES / _INDEX_CORR_SHORT`，改从注册表导入。
- 新增 `_registry / _registry_resolve / _latest_panel_as_of / _cache_get / _cache_put`。
- `_get_entity_relations` 入口先解析实体：
  - 股票支持「贵州茅台」「茅台」。
  - 指数支持「沪深300」「创业板」。
  - 转债支持「圣晖转债」。
  - 行业支持名称。
  - 实体与顶层都返回 `registry`（`id / matched_by / matched_alias / alias_count / registry_as_of`）和 `aliases`。
- `_industry_crowding` 加缓存，结果带 `cache_hit`。
- `_stock_change_map` 直接使用传入面板，不再重复读两个 parquet。
- `_index_performance`、`_index_market_links` 加缓存；关系 `target` 回传 `cache_hit`。

`prompt.py`：

- 实体名可直接作为 `code` 传入。
- 歧义只报 `candidates`，不自行选一个。
- `cache_hit=true` 仍按返回的 `as_of` 引用，不把缓存时间当数据时间。

## 4. 验证

### 4.1 自动化

```bash
docker exec -w /app tsp /app/.venv/bin/python -m pytest -q \
  tests/test_assistant_entity_registry.py \
  -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function
```

结果：`6 passed`。

助手全量：

```bash
docker exec -w /app tsp sh -c '/app/.venv/bin/python -m pytest -q \
  tests/test_assistant*.py \
  -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function'
```

结果：`78 passed`。

覆盖：

- 股票名称 / 代码 / 模糊匹配。
- 转债名称、指数别名。
- 关系表幂等重建与计数。
- 缓存 `as_of` 命中、跨日不命中、过期删除。
- 行业拥挤度缓存。
- 同名指数不误判歧义。

### 4.2 真实数据

容器内建表 `18.2–19.35s`，`as_of=2026-12-15`。解析抽查：

| 输入 | 结果 |
| --- | --- |
| 贵州茅台 | `stock:600519.SH`，`matched_by=name` |
| 茅台 | `stock:600519.SH`，`matched_by=fuzzy` |
| 沪深300 | `index:000300.SH`，`matched_by=alias` |
| 创业板 | `index:399006.SZ`，`matched_by=alias` |
| 圣晖转债 | `cb:113712`，`matched_by=name` |
| 专业工程 | `industry:专业工程`，`matched_by=name` |

真实工具冷热耗时（同查询重复执行）：

| 查询 | 冷 | 热 |
| --- | --- | --- |
| 股票关系 | 467ms | 134ms |
| 指数关系 | 367ms | 108ms |

行业关系 `target.cache_hit` 首次 `false`，第二次 `true`。

### 4.3 真实浏览器（测试账号，临时 Pro）

测试账号 `p0test@lazhuzai.com`（`user_id=47`）临时改为 Pro，验收后已恢复 `role='free'`、`subscription_expires_at=NULL`、`ai_daily_limit=10`、`ai_daily_used=9`。

问题：

> 用实体注册表查一下贵州茅台所属行业和该行业成交占比，再查沪深300的市场指标关系；实体名直接按名称解析，并说明是否命中缓存

回答要点：

- 贵州茅台按名称解析成功：`matched_by=name`，别名共 3 个；所属行业白酒Ⅱ（东财口径），行业成交占比 1.09%、排名 20；行业口径前 5 集中度 30.96%。
- 同时单列市场指标页口径：前5行业成交占比 42.2%，前五为电子信息、电子器件、机械行业、次新股、汽车制造；明确提示 30.96% 与 42.2% 口径不同，不能直接比较。
- 沪深300按别名解析成功：`matched_by=alias`，别名共 3 个；收盘 3991.33、当日 -0.17%、近 5 日 -0.56%、近 20 日 +0.37%、成交额 3638.57 亿。
- 市场指标读数：前5%成交占比 42.5%（分位 72）、全A成交额 13538.0 亿（分位 64）、前5行业成交占比 42.2%（分位 40）、行业涨跌离散度 0.99、沪市核心ETF净申购 -1.0 亿、大盘/小盘 0.644。
- 相关性：2020 年前 -0.23、2020 年以来 +0.17、近 500 日 +0.27；明确写「统计相关，不是因果，也不作涨跌预测」。
- 所有动态关系均返回 `cache_hit=true`，`data_gaps` 为空；ETF 净申购 `as_of=2026-12-14`，其余 `2026-12-15`，回答单独提示日期差异。

配额从 `AI 9/100` 变为 `AI 10/100`，随后恢复免费版显示 `AI 9/10`。

## 5. 已知问题与后续

1. 注册表构建是全量重建，当前 19 秒可接受；数据表继续增大后需要改成增量更新或后台预热，避免首次对话等待。
2. 同名指数目前靠内置 alias 优先级解决；后续新增指数仍需补别名，不能只靠模糊匹配。
3. 行业双口径仍在：关系用东财，市场指标页用同花顺。彻底统一需要把页面指标切到同一分类表，或在注册表层做行业名映射。
4. 别名表当前来自维表名称 + 内置白名单，没有用户侧别名；若要做「我常叫它 XX」，需要另建用户级别名层，不能写进平台共享表。
5. 缓存是本地 SQLite 文件，单机容器可用；多副本部署时需要换共享缓存或按副本各自预热。
