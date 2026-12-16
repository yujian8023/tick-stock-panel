# 产业链研究模块：可行性调研与落地方案

> 日期：2026-12-16　版本：v1　状态：调研完成，方案待确认后开工 P0
> 范围：蜡烛仔（tick-stock-panel）新增「产业链研究」菜单；本文只做调研、数据验证与工程设计，不改业务代码。

## 一、结论摘要

**可以落地，而且不需要引入图数据库。** 产业链研究在蜡烛仔里应拆成三件事：一张人工可维护的「环节—节点—公司」关系表、一套由现有行情/财务数据算出的「环节景气」指标、一个按环节展开的只读研究页。数据量在万级节点以内，Polars + 内存图遍历足够，前端用项目已内置的 ECharts graph 即可画图，不必上 Neo4j、G6 或独立图服务。

三条结论决定方案走向：

1. **开源项目里只有 ChainKnowledgeGraph 提供「产品级上下游」数据，但它是 2021 年快照、噪声大（示例里有「红豆薏米仁汤→冰糖」这类菜谱关系），只能当种子，不能当产品数据源。** 真正可持续的公司→产品映射来自东财 F10 主营构成，本次已实测可用。
2. **LLM 图谱工具（LLM Graph Builder、KAG）值得借鉴 schema 约束抽取的做法，但不适合直接部署。** 它们是文档→Neo4j 的通用管线，接入成本高于收益；产业链环节定义主观、需要人工确认，纯自动抽取反而制造维护负担。
3. **景气度必须用「行情代理 + 财务」先做出来，产业侧硬数据（价格、开工率、库存）作为人工可选的增强项。** 按项目既有约定，新指标先与上证指数做顶底识别回测，不达标只展示、不进「顶底命中统计」。

推荐的最小闭环（P0）：

- 3 条链（半导体、光伏、新能源车）人工定环节 → 导入 ChainKG 产品子图 + 东财主营构成映射公司 → 产业链总览页 + 链详情页（环节 + 公司表 + 关系图）。
- 每环节给出等权指数、近 5 日超额、成交占比、上涨家数占比四个月度可用的代理指标，先不做景气综合分。

## 二、现状盘点

| 已有能力 | 位置 | 对本模块的价值 |
| --- | --- | --- |
| 概念快照（东财，576 个概念、8.8 万关系） | `data/ext_data/ext_gn_em`、`services/concept_sync.py` | 概念可作为链的「题材入口」；采集/完整性写法可复用 |
| 行业分类（东财 129 / 同花顺 49） | `data/ext_data/ext_hy_em`、`ext_hy_ths` | 链的行业锚点；沿用现有口径，不新建分类 |
| 板块生命周期（seed/ignite/accel/climax/ebb） | `services/sector_lifecycle.py`、`/api/sector-lifecycle` | 环节阶段判定、合成指数、量比算法可直接复用 |
| 实体注册表（股票/指数/行业/概念/转债） | `custom/assistant/entity_registry.py` | 公司、行业别名解析；后续链节点可作为新实体类型接入 |
| 日 K / enriched / 财务 / 公告 / 新闻 | `tsp-data/kline_daily_enriched`、`financials`、`news` | 环节指数、成交占比、财务景气、事件时间线的原料 |
| 市场指标库与顶底共振 | `services/market_metrics.py`、`/api/market-metrics` | 新指标的目录、分位、信号、回测口径参照 |
| 自定义数据源（六类数据集） | `docs/custom-data-source.md` | 产业侧人工数据（价格/开工率）可走 ext_data，不必改代码 |

缺口也很清楚：

- 没有「环节/节点」这一层实体，概念和行业都是平面分类，表达不了「上游材料→中游制造→下游应用」。
- 没有公司→产品/环节的权重关系，也没有主营构成数据（`financials` 只有三表与指标，不含分产品收入）。
- 没有产业链维度的聚合指标与页面。

## 三、开源项目调研

### 3.1 对比表

| 项目 | 规模（检索时） | 许可 | 能提供什么 | 是否采用 |
| --- | --- | --- | --- | --- |
| [liuhuanyong/ChainKnowledgeGraph](https://github.com/liuhuanyong/ChainKnowledgeGraph) | 785★ | 仓库未明确标注，引入前需核对 | A 股公司 4654、行业 511、产品 95559；6 类关系；JSONL 数据文件 | **采用为种子**，仅内部研究用 |
| [lemonhu/stock-knowledge-graph](https://github.com/lemonhu/stock-knowledge-graph) | 1.8k★ | MIT | 从网页抽取行业/概念/高管，生成 Neo4j CSV；教学型 | 不采用（能力已被现有概念/行业覆盖） |
| [neo4j-labs/llm-graph-builder](https://github.com/neo4j-labs/llm-graph-builder) | 4.9k★ | Apache-2.0 | 文档→LLM 抽取→Neo4j；支持自定义 schema；GraphRAG 问答 | 借鉴 schema 约束思路，不部署 |
| [OpenSPG/KAG](https://github.com/OpenSPG/KAG) | — | Apache-2.0 | 严格 schema 的领域图谱引擎 + 逻辑推理问答 | 不采用（部署重、与现有栈不匹配） |
| [OpenBB](https://github.com/OpenBB-finance/OpenBB) | 50k+★ | AGPL-3.0 | 多源数据统一接入、投研工作台；无产业链上下游模型 | 只借鉴 provider 契约，不引入 |
| [AKShare](https://github.com/akfamily/akshare) | — | MIT | 东财主营构成、同花顺主营介绍、板块数据接口 | **作为接口参考**，采集逻辑自写（项目已有先例） |
| ECharts | 项目已内置 5.5 | Apache-2.0 | graph / sankey / 关系图，支持自定义坐标 | **采用**（零新增依赖） |
| [AntV G6](https://github.com/antvis/G6) | — | 以仓库为准 | 更强的大图布局与交互（dagre、组合、展开收起） | P1 再评估，P0 不引入 |

### 3.2 逐个拆解

**ChainKnowledgeGraph（最贴合，但只能当种子）**

- 模型：公司 / 行业 / 产品三类实体；关系为「公司所属行业、行业上级、产品上游原料、产品下游产品、公司主营产品、产品小类」。
- 数据形态：`data/*.json` 是 **JSONL 三元组**，不是 Neo4j 导出。实测 `company_product.json`：

```json
{"company_code": "688268.SH", "product_name": "特种气体", "rel_weight": 0.510725, "rel": "主营产品", "company_name": "华特气体"}
```

- 有价值的是 `rel_weight`（收入权重）和产品上下游边，能直接初始化「公司→产品→环节」。
- 问题：数据停在 2021 年（公司 4654 家，缺近四年新股）；产品抽取来源杂、粒度不一致；`industry.json`、`company_industry.json`、`industry_industry.json` 在 Gitee 镜像上被平台按内容拦截，需从 GitHub 原仓库取（当前环境 GitHub raw 不可达，需代理或手工下载）。
- 结论：**离线导入一次，按目标链做子图筛选 + 人工校验，不作为在线数据源。**

**stock-knowledge-graph（教学项目，不采用）**

- 本质是「抓同花顺行业/概念/高管 → 拼 Neo4j CSV」的教学仓库，数据 2020 年停更。
- 它的图谱设计（公司、行业、概念、人四类节点）与项目现有 `entity_registry` 重叠，产业链上下游完全没有覆盖。

**LLM Graph Builder（方法论参考）**

- 架构是 React + FastAPI + LangChain `LLMGraphTransformer` + Neo4j，支持上传 PDF/网页，按自定义 schema 抽节点和关系，再做 GraphRAG 问答。
- 可借鉴两点：① 先定 schema（节点类型、关系类型、允许的属性），再让模型填槽，比开放抽取稳定；② 抽取结果保留来源文档与置信度，便于审核。
- 不部署的原因：为几十条链引入 Neo4j + 容器 + 向量库，运维成本远超收益；项目已有 AI Provider 与 JSON 报告机制，直接复用更轻。

**OpenSPG/KAG（不采用）**

- 蚂蚁开源的语义增强图谱引擎，强 schema、规则推理、逻辑形式问答，适合严肃的领域知识库。
- 但它是独立服务（Docker + 图存储 + 任务调度），与蜡烛仔「单进程 FastAPI + parquet」的形态冲突。

**OpenBB（只借鉴架构）**

- 数据 provider 抽象（统一 `query` + 标准化输出）值得参考，项目已有 `data_providers` 契约，不需要再引一层。
- OpenBB 本身没有产业链模型，不能解决本需求。

**AKShare（接口参考，不新增依赖）**

- 提供 `stock_zygc_em`（东财主营构成）、`stock_zyjs_ths`（同花顺主营介绍）、板块行情等接口。项目一贯自写采集脚本（如 `scripts/pull_concept_em_datacenter.py`），避免把 akshare 作为运行时依赖。

### 3.3 取舍结论

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 图存储 | Parquet 三表 + 内存图 | 节点 <1 万，无需图数据库 |
| 图渲染 | ECharts graph + 自算分层坐标 | 已有依赖；产业链是有向无环分层图，坐标可控 |
| 公司映射 | 东财 F10 主营构成为主，ChainKG 权重为辅 | 前者当期、结构化；后者有历史权重但旧 |
| 关系抽取 | 规则 + 人工审核；LLM 只产出候选 | 环节定义主观，自动入库会污染 |
| 景气指标 | 行情代理先行，产业数据可选 | 硬数据难稳定获取；先保证可解释、可回测 |

## 四、数据源验证（2026-12-16 实测）

### 4.1 东财 F10 主营构成：可用

```text
GET https://emweb.securities.eastmoney.com/PC_HSF10/BusinessAnalysis/PageAjax?code=SH600519
UA: Mozilla/5.0   压缩: gzip（需 --compressed）
```

返回三个键：

| 键 | 内容 | 用途 |
| --- | --- | --- |
| `zyfw` | 经营范围（长文本） | 链归属的辅助判断 |
| `zygcfx` | 主营构成，多报告期 | **公司→产品/行业/地区**，含收入与占比 |
| `jyps` | 经营评述（长文本，按报告期） | LLM 抽取上下游、产能、客户的原料 |

`zygcfx` 字段（实测）：`SECUCODE`、`REPORT_DATE`、`MAINOP_TYPE`（1=按行业、2=按产品、3=按地区）、`ITEM_NAME`、`MAIN_BUSINESS_INCOME`、`MBI_RATIO`（小数，0.862=86.2%）、`GROSS_RPROFIT_RATIO`（本期为 null，年报期才有）。

抽查结果：

| 代码 | 返回行数 | 按产品示例 |
| --- | --- | --- |
| 600519 贵州茅台 | 多期 | 茅台酒 86.2%、系列酒 13.7% |
| 300750 宁德时代 | 177 | 动力电池系统 69.4%、储能电池系统 19.2% |
| 688981 中芯国际 | 175 | 集成电路晶圆代工 92.8%、其他 7.2% |

结论：**这是公司→产品权重的主数据源**。`MBI_RATIO` 可直接作为公司在该环节的收入权重；`MAINOP_TYPE=1` 的行业项用于链归属校验。

风险与约束：

- 单股一请求，5666 只全量需要限速（建议 5 req/s、4 线程，约 20 分钟），必须断点续传、失败重试、完整性标记；参考 `concept_sync.py` 的 `part.partial.parquet` + `meta.json` 写法。
- 本次只抽查 3 只，**未做并发压测**，P0 第一步要跑 50 只的限流试验，确认无封禁再全量。
- 毛利率本期为空，财务景气优先用利润表的营收/净利同比，不依赖该字段。

### 4.2 同花顺主营介绍：可访问，非结构化

```text
GET https://basic.10jqka.com.cn/600519/operate.html   （GBK 编码）
```

返回完整 F10 页面，包含主营业务、产品名称、经营范围等，需要 HTML 解析。作为东财缺失时的兜底，不进主链路（同花顺对高频访问更敏感）。

### 4.3 ChainKnowledgeGraph 数据：可获取，部分文件受限

- Gitee 镜像 `https://gitee.com/wxapril/ChainKnowledgeGraph` 的 `data/` 目录可通过 API 列出；`product_product.json`、`company_product.json` 实测可下载，为 JSONL。
- `industry.json`、`company_industry.json`、`industry_industry.json` 在 Gitee 返回「content may contain violation information」，需从 GitHub 原仓库获取。
- 导入前必须做：编码统一、实体去重、目标链子图筛选、边置信度标注（`source=chainkg_2021`）。

### 4.4 项目内部数据：直接复用

| 数据 | 路径 | 用途 |
| --- | --- | --- |
| 日 K enriched | `tsp-data/kline_daily_enriched` | 环节等权指数、超额、量比、成交额 |
| 财务三表 + 指标 | `tsp-data/financials/*` | 环节营收/净利增速、毛利率 |
| 概念/行业快照 | `ext_data/ext_gn_em`、`ext_hy_em` | 链的题材入口与行业校验 |
| 公告/新闻 | `services/news.py`、`ai_assistant` | 事件时间线 |
| 板块生命周期 | `/api/sector-lifecycle` | 环节阶段 badge 复用 |

## 五、产品设计

### 5.1 页面结构

新增菜单「产业链」，归入「行情分析」组，路由 `/industry-chain`。页面三栏：

```text
┌───────────────┬──────────────────────────────────┬────────────────────┐
│ 链列表/搜索    │ 产业链关系图（上→下分层）           │ 环节面板            │
│ 半导体         │  [上游] 硅片 光刻胶 电子特气        │ 环节名称 / 阶段      │
│ 光伏           │     ↓      ↓       ↓             │ 指数走势（迷你）     │
│ 新能源车       │  [中游] 晶圆代工 封测 设备          │ 近5日/20日超额       │
│ 机器人         │     ↓      ↓       ↓             │ 成交占比 / 上涨占比  │
│ ...           │  [下游] 设计 模组 终端              │ 公司表（可排序）     │
└───────────────┴──────────────────────────────────┴────────────────────┘
```

链详情页（`/industry-chain/:chainId`）复用同一布局，增加：

- 顶部：链简介、更新时间、数据来源标记、阶段统计（各环节处于什么阶段）。
- 环节点击：右侧面板切换到该环节，展示公司表（名称、代码、权重、涨跌幅、成交额、换手、PE、营收增速）。
- 节点点击：显示节点说明、上下游相邻节点、相关公司、证据来源。
- 公司行交互遵循项目约定：**名称/代码 → `StockPreviewDialog` 日 K·分时；行内其他位置 → 环节内公司详情（暂不新开页，先用抽屉）**。

### 5.2 核心研究场景

| 场景 | 页面回答 | 依赖 |
| --- | --- | --- |
| 这条链现在哪一环最强 | 环节热力条：近 5 日超额、成交占比、上涨家数 | 行情聚合 |
| 龙头是谁、纯度多少 | 公司表按收入权重排序，标注多环节重叠 | 主营构成 |
| 上游涨价传到哪了 | 节点关系图 + 各环节毛利/营收增速对比 | 财务 + 人工事件 |
| 今天为什么动 | 环节事件时间线（涨价、扩产、政策、技术） | 公告/新闻 + 人工 |
| 个股属于哪条链 | 个股页侧栏「所属产业链」 | 映射表 |

### 5.3 明确不做

- 不做「自动生成全市场产业链」：环节划分主观，自动生成无法审核。
- 不做产业链指数产品/基金对标：没有授权数据，容易误导。
- P0 不做 LLM 问答：先把结构化数据与页面跑通。

## 六、数据模型

运行时目录 `data/industry_chain/`（不提交 Git），五张 Parquet + 一份 `meta.json`：

### 6.1 chain.parquet

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| chain_id | str | 稳定 slug，如 `semiconductor` |
| name | str | 半导体 |
| aliases | list[str] | 别名/题材词 |
| summary | str | 一句话定位 |
| source | str | `manual` / `chainkg` |
| version | str | 语义版本，人工修改递增 |
| updated_at | datetime | |

### 6.2 node.parquet

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| node_id | str | `semiconductor/wafer` |
| chain_id | str | |
| name | str | 硅片 |
| tier | str | `up` / `mid` / `down` |
| level | int | 0 起，用于分层布局 |
| parent_id | str? | 子环节挂靠 |
| kind | str | `material` / `equipment` / `product` / `segment` |
| summary | str | 环节说明 |
| aliases | list[str] | 用于主营产品名匹配 |
| sort | int | 同层顺序 |

### 6.3 edge.parquet

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| src_id / dst_id | str | 节点 ID |
| relation | str | `supply`（上游→下游）/ `belong` / `derive` |
| weight | float? | 关系强度（可选） |
| evidence_type | str | `seed` / `report` / `announcement` / `llm` / `manual` |
| evidence_ref | str? | URL、公告 ID、研报标题 |
| confidence | float | 0–1；<0.6 不进主图 |
| updated_at | datetime | |

### 6.4 company.parquet

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| node_id | str | |
| symbol | str | `600519.SH` |
| name | str | |
| role | str | `leader` / `member` / `related` |
| revenue_share | float? | 主营构成占比（0–1） |
| report_date | date? | 主营构成报告期 |
| source | str | `em_zygc` / `chainkg` / `manual` |
| confidence | float | |

### 6.5 metric.parquet（P1）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| chain_id / node_id | str | node 为空表示全链 |
| date | date | 交易日 |
| metric_key | str | `idx` / `excess5` / `amount_share` / `up_ratio` / `limit_count` |
| value | float | |

`meta.json` 记录各文件行数、生成时间、数据源版本、完整性标记，供 `/health` 与页面角标读取。

## 七、采集与构建流程

```text
① 人工定义链（JSON 配置） ──┐
② ChainKG 导入产品子图 ────┼→ ③ 实体归一/别名词典 → ④ 生成节点与边（候选）
⑤ 东财主营构成全量抓取 ────┘                         ↓
                                          ⑥ 规则匹配公司→节点（占比+名称）
                                                     ↓
                                          ⑦ 人工审核工作台（CSV/JSON 编辑）
                                                     ↓
                                          ⑧ 发布：data/industry_chain/*.parquet
                                                     ↓
                                          ⑨ 服务加载 → API → 前端
```

### 7.1 脚本清单

| 脚本 | 作用 | 关键约束 |
| --- | --- | --- |
| `scripts/pull_zygc_em.py` | 全量抓主营构成 | 5 req/s、断点续传、完整性标记、`part.partial.parquet` |
| `scripts/import_chain_seed.py` | 导入 ChainKG 子图 | 只保留目标链白名单节点/邻居；标注 2021 来源 |
| `scripts/build_chain_company_map.py` | 主营产品→节点匹配 | 别名词典优先，模糊匹配阈值 ≥0.85 才自动，其余进候选池 |
| `scripts/validate_chain_data.py` | 数据校验 | 每个节点有公司、每条边有证据、无环、层级单调 |
| `scripts/chain_topbot_backtest.py`（P1） | 指标顶底识别回测 | 输出 JSON 报告，不通过则标记 `signal_eligible=false` |

### 7.2 链配置示例

```json
{
  "chain_id": "semiconductor",
  "name": "半导体",
  "aliases": ["芯片", "集成电路"],
  "nodes": [
    {"node_id": "semiconductor/silicon_wafer", "name": "硅片", "tier": "up", "level": 0, "kind": "material"},
    {"node_id": "semiconductor/photoresist", "name": "光刻胶", "tier": "up", "level": 0, "kind": "material"},
    {"node_id": "semiconductor/foundry", "name": "晶圆代工", "tier": "mid", "level": 1, "kind": "segment"},
    {"node_id": "semiconductor/equipment", "name": "半导体设备", "tier": "up", "level": 0, "kind": "equipment"},
    {"node_id": "semiconductor/design", "name": "芯片设计", "tier": "down", "level": 2, "kind": "segment"}
  ],
  "edges": [
    {"src": "semiconductor/silicon_wafer", "dst": "semiconductor/foundry", "relation": "supply"},
    {"src": "semiconductor/photoresist", "dst": "semiconductor/foundry", "relation": "supply"},
    {"src": "semiconductor/equipment", "dst": "semiconductor/foundry", "relation": "supply"}
  ]
}
```

### 7.3 审核原则

- 公司进入某环节必须满足其一：主营构成占比 ≥10%、ChainKG 权重 ≥0.1、人工确认。
- 一个公司可以属于多个环节（如中芯国际同时是晶圆代工与设备客户），但主环节只保留一个 `leader/member`，其余为 `related`。
- 所有 LLM 产出的边先进 `candidate.parquet`，人工审核后才进 `edge.parquet`。

## 八、指标与算法

### 8.1 P0 代理指标（只依赖行情）

| 指标 | 定义 | 说明 |
| --- | --- | --- |
| `node_idx` | 环节成分股等权日收益累乘 | 复用 `sector_lifecycle` 的合成指数写法 |
| `excess5` | 环节 5 日收益 − 上证 5 日收益 | 相对强弱，主排序字段 |
| `amount_share` | 环节成交额 / 全 A 成交额 | 资金聚集度；注意分子分母同口径 |
| `up_ratio` | 环节内上涨家数 / 有效家数 | 扩散度 |
| `limit_count` | 环节内涨停家数 | 情绪极值 |

性能：一只股票一天一行，5666 只 × 250 日 ≈ 140 万行，Polars 聚合 <1s；结果按交易日缓存到 `metric.parquet`，页面读缓存。

### 8.2 P1 景气综合分（可选）

`heat = 0.4*z(excess5) + 0.2*z(amount_share 分位) + 0.2*z(up_ratio) + 0.2*z(量比)`，z 为链内横截面标准化。**只在通过顶底回测后才对外显示为「景气信号」，否则只显示原始分量。**

### 8.3 顶底识别力回测（项目硬性约定）

新增市场指标必须先证明对顶底的识别力，流程固定：

1. **标签**：以上证指数为准，取 20 日滚动高点/低点（前后各 10 日为极值），得到顶/底事件集；至少覆盖 2019 年以来 5 次顶、5 次底。
2. **指标**：环节 `excess5` 与 `heat`，以及全链合成值；对照组为随机指标与全 A 成交额。
3. **评估**：顶/底前后 ±5 个交易日的命中率、AUC、平均领先天数；分链、分环节各出一张表。
4. **门槛**：顶底命中率 ≥ 60% 且比基线高 10pp，样本 ≥5 次顶底，才写 `signal_eligible=true`，进入「顶底命中统计」。
5. **产出**：`docs/industry-chain-topbot-report.md` + `data/industry_chain/topbot_report.json`，页面角标显示「未通过回测/仅展示」。

不达标不删除指标，只降级为展示项——这与市场指标页的「逃顶抄底共振」口径保持一致。

## 九、后端设计

### 9.1 模块划分

| 文件 | 职责 |
| --- | --- |
| `backend/app/services/industry_chain.py` | 加载 parquet、构图、环节聚合、上下游遍历、缓存 |
| `backend/app/api/industry_chain.py` | 薄 API 层，参数校验与响应映射 |
| `backend/app/main.py` | `include_router(industry_chain.router)` |
| `backend/tests/test_industry_chain.py` | 构图、聚合、口径、边界 |

不引入 Neo4j / networkx：图遍历用 BFS，节点上限 1000/链，路径深度 ≤3。

### 9.2 API 草案

| 方法 | 路径 | 返回 |
| --- | --- | --- |
| GET | `/api/industry-chain/catalog` | 链列表：涨跌、阶段、环节数、公司数、更新时间 |
| GET | `/api/industry-chain/{chain_id}` | 链元数据 + 环节树 + 各环节快照 |
| GET | `/api/industry-chain/{chain_id}/graph?node_id=&depth=2` | 节点/边（含置信度、来源） |
| GET | `/api/industry-chain/{chain_id}/nodes/{node_key}` | 环节详情 + 公司表（行情/财务合并） |
| GET | `/api/industry-chain/{chain_id}/metrics?range=120` | 环节指数序列（缓存） |
| GET | `/api/industry-chain/company/{symbol}` | 个股所属链/环节（个股页侧栏） |
| GET | `/api/industry-chain/search?q=` | 链/节点/公司联想 |

缓存策略：链静态数据进程内加载（按 `meta.json` mtime 失效）；行情聚合结果 60s TTL，与概念分析页一致。

### 9.3 口径约束

- 环节指数用**前复权收盘价**，收益用 `change_pct` 小数制，聚合后转百分比；不得混用原始价。
- 成交额单位统一为元，前端再转亿；成交占比分子分母都取同一交易日、同一股票池。
- 财务数据按**公告日**对齐，禁止用报告期提前；同比增速取最近 8 期。
- 链成分是当前快照，历史回测必须标注「成分不回溯」，与 `sector_lifecycle` 的静态成分口径一致。

## 十、前端设计

### 10.1 改动点

| 文件 | 改动 |
| --- | --- |
| `frontend/src/pages/IndustryChain.tsx` | 新页面（列表 + 详情共用） |
| `frontend/src/router.tsx` | 懒加载 + `/industry-chain`、`/industry-chain/:chainId` |
| `frontend/src/components/Layout.tsx` | 菜单项「产业链」，`group: '行情分析'` |
| `frontend/src/lib/api.ts` | 新增类型与请求函数 |
| `frontend/src/lib/queryKeys.ts` | `industryChain` 查询键 |
| `frontend/src/components/industry-chain/*` | 图、环节面板、公司表（可拆） |

### 10.2 图布局

- 使用 ECharts `graph`，`layout: 'none'`，坐标自行计算：按 `level` 分列（x = level × 220），同层节点按 `sort` 均匀分布（y）。
- 节点大小按环节公司数或成交额映射；颜色按阶段（复刻 `SectorStageBadge` 的色板）。
- 边用曲线，`supply` 实线、`belong` 虚线；置信度 <0.6 的边默认隐藏，可在「显示候选关系」开关下查看。
- 节点 >150 时默认只画两层，点击展开；避免一次性渲染全图。

### 10.3 复用组件

- `PageHeader`、`EmptyState`、`StockPreviewDialog`、`fmtPct` / `priceColorClass`、`AnalysisConfigDialog`（字段配置可选）。
- 阶段 badge 直接复用 `SectorStageBadge`，不复制一套颜色。

### 10.4 性能与体验

- 链详情首屏只请求 `catalog + chain`，图与公司表按需请求；切换环节不重载整页。
- 公司表用虚拟列表（项目已有 `@tanstack/react-virtual`），单环节最多 200 行。
- 页面空态给出「数据未构建，运行 scripts/build_chain_company_map.py」的运维提示，不显示空白图。

## 十一、与 AI 助手集成（P2）

- 在 `entity_registry` 增加 `chain` 与 `chain_node` 实体，关系：`stock belongs_to_chain_node node`、`node belongs_to_chain chain`、`node upstream_of node`。
- 复用 `get_entity_relations` 工具，让助手回答「半导体设备有哪些公司」「光伏上游是什么」。
- 产业链问答不新增工具，避免工具膨胀；P2 只扩展实体类型与关系类型。
- 权限：链库是平台共享只读知识（与注册表一致）；用户自建链（P2 可选）落 `user_data`，按租户隔离。

## 十二、分阶段计划

### P0：数据底座 + 只读页（约 8–10 人日）

| 任务 | 产出 | 估时 |
| --- | --- | --- |
| 限流试验 + 主营构成全量抓取 | `pull_zygc_em.py`、`ext_data/ext_zygc_em/` | 1.5d |
| 3 条链人工配置 | `configs/chains/*.json` | 1d |
| ChainKG 子图导入 + 归一 | `import_chain_seed.py` | 1d |
| 公司→节点映射 + 审核 | `build_chain_company_map.py`、候选 CSV | 1.5d |
| 服务与 API | `services/industry_chain.py`、`api/industry_chain.py` | 2d |
| 前端页面 | `IndustryChain.tsx`、图、公司表 | 3d |
| 测试 + 文档 | 单测、数据字典、操作说明 | 1d |

验收：3 条链可打开；每链 ≥3 环节、每环节 ≥5 公司；图节点 ≥30；主营映射覆盖率 ≥60%；页面 P95 首屏 <1.5s；后端单测通过。

### P1：景气与事件（约 6–8 人日）

- 环节指数与四个代理指标、缓存表。
- 事件时间线（公告/新闻按链节点匹配）。
- 顶底识别回测脚本与报告；通过才打开「景气信号」。
- 个股页侧栏「所属产业链」。

### P2：AI 抽取与用户自建（约 8–12 人日）

- 年报「经营评述」+ 研报 LLM 抽取候选边（schema 约束、来源与置信度）。
- 审核工作台（候选边列表、批量接受/拒绝）。
- 助手实体与关系扩展。
- 用户自建链（可选，租户私有）。

## 十三、验收标准

| 维度 | 标准 |
| --- | --- |
| 数据完整性 | 每条链的节点均有 `tier/level`，每条边有 `evidence_type`；无环；`meta.json` 标记 complete |
| 映射质量 | 抽样 30 家公司人工核对，错配 ≤2 家；覆盖率 ≥60% |
| 口径 | 单测覆盖：小数/百分比、复权价、成交额单位、财务公告日 |
| 性能 | catalog <100ms；graph（300 节点）<300ms；页面首屏 <1.5s |
| 回测 | 顶底报告可复现；未通过指标明确标注「仅展示」 |
| 兼容 | 不改变概念/行业/市场指标既有口径；菜单与路由不影响旧链接 |

## 十四、风险与合规

| 风险 | 影响 | 应对 |
| --- | --- | --- |
| ChainKG 数据版权与来源 | 不能对外分发原始数据 | 仅内部研究与衍生展示；标注 `source=chainkg_2021`；对外不提供原始文件 |
| 环节划分主观 | 不同用户认知不一致 | 链定义人工确认、版本化；页面展示「口径说明」 |
| 主营产品名称不统一 | 映射错配 | 别名词典 + 阈值 + 人工审核；置信度低的不进主图 |
| 东财限流/封禁 | 全量抓取失败 | 限速、分批、断点续传、失败保留上一版；先做 50 只压测 |
| 幸存者偏差 | 历史回测偏乐观 | 标注静态成分；回测只用当时已上市且已披露的公司 |
| 数据更新滞后 | 新上市公司缺失 | 每周增量刷新；页面显示 `updated_at` 与覆盖率 |
| 合规 | 被理解为投资建议 | 页面固定免责声明；不输出买卖信号，只做研究展示 |

## 十五、参考

- ChainKnowledgeGraph：<https://github.com/liuhuanyong/ChainKnowledgeGraph>（Gitee 镜像：<https://gitee.com/wxapril/ChainKnowledgeGraph>）
- stock-knowledge-graph：<https://github.com/lemonhu/stock-knowledge-graph>
- Neo4j LLM Graph Builder：<https://github.com/neo4j-labs/llm-graph-builder>
- OpenSPG/KAG：<https://github.com/OpenSPG/KAG>
- OpenBB：<https://github.com/OpenBB-finance/OpenBB>
- AKShare 主营构成文档：<https://akshare.akfamily.xyz/data/stock/stock.html>
- AntV G6 dagre 布局：<https://g6.antv.antgroup.com/zh/manual/layout/DagreLayout.md>
- 项目内参考：`docs/ai-assistant-p2c-concepts-industry-profile.md`、`docs/concept-rank-space-split-fix-2026-12.md`、`docs/custom-data-source.md`

## 附：字段样例（东财主营构成）

```json
{
  "SECUCODE": "600519.SH",
  "REPORT_DATE": "2026-09-30 00:00:00",
  "MAINOP_TYPE": "2",
  "ITEM_NAME": "茅台酒",
  "MAIN_BUSINESS_INCOME": 112925452300,
  "MBI_RATIO": 0.862219,
  "GROSS_RPROFIT_RATIO": null,
  "RANK": 1
}
```
