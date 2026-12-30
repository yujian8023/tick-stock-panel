# AI 算力产业链：新增大模型与算力需求节点（2026-12-30）

## 1. 背景与判断

AI 算力链原先只有硬件供给环节：上游芯片、存储、封装、设备、材料，中游光模块、铜连接、PCB、电源、液冷，下游服务器、IDC/云，共 12 个节点。页面列表文案提到「大模型」，但看板没有承载主体，DeepSeek、OpenAI 这类模型公司无处可放。

核对后按「需求侧」处理，不把模型硬塞进供给链：

- 大模型训练/推理是算力的消耗端，不是零部件供给端；放在下游末端，价值流才闭合。
- OpenAI、Mistral AI、Cohere 等未上市；Anthropic 已上市但本系统无美股行情，都不能给 A 股口径的财务与三高结论。
- 科大讯飞、三六零、昆仑万维等 A 股公司有模型发布，但模型收入未在年报单列，只能记 `pending`，不能升 `solid`。
- 港股与海外上市平台（商汤、百度、腾讯、Microsoft、Alphabet、Meta、Amazon）在本系统内没有 A 股行情/财务口径，记 `reference`，只做位置参考。

因此采用 **A 方案**：同链新增 `down/model` 节点，名称「大模型与算力需求」，作为需求侧入口；不另开一条「AI 模型与应用」链，也不只做说明区。

## 2. 节点口径

| 字段 | 值 |
| --- | --- |
| `node_id` | `down/model` |
| 名称 | 大模型与算力需求 |
| 层级 | `down`，`order=3`，`level=2` |
| 本地化 | `partial` |
| 护城河分 | 90 |
| 三高口径 | `na`（不适用） |
| 定位说明 | 模型训练/推理与 API 服务，是算力链的需求侧；算法效率反向影响单位 token 的算力消耗 |

三高不适用原因写入节点 `sangao_note`：模型厂多为未上市或模型收入未单列，三高财务口径不适用；本节点只做需求侧位置参考。

`tiers.down.hint` 同步改为「服务器整机、IDC/云与大模型需求侧，把算力交付并消耗出去」；`bands.caliber` 补一句：大模型与算力需求属于需求侧，不参与本迁移带分档。因此「权重迁移带」视图不会出现该节点，避免把需求侧混进供给权重。

## 3. 主体名单（24 家）

### 3.1 中国基础模型（未上市，5 家，`reference`）

| 主体 | 代号 | 模型 | rank |
| --- | --- | --- | --- |
| DeepSeek | `DEEPSEEK` | DeepSeek V3/R1 系列 | 1 |
| 月之暗面 | `MOONSHOT` | Kimi | 2 |
| 百川智能 | `BAICHUAN` | Baichuan 系列 | 3 |
| 阶跃星辰 | `STEPFUN` | Step 系列 | 4 |
| 字节跳动 · 豆包 | `DOUBAO` | 豆包大模型 | 5 |

### 3.2 中国上市模型（A 股，5 家，`pending`）

| 主体 | 代码 | 模型 |
| --- | --- | --- |
| 科大讯飞 | `002230.SZ` | 星火大模型 |
| 三六零 | `601360.SH` | 360 智脑 |
| 昆仑万维 | `300418.SZ` | 天工大模型 |
| 云从科技 | `688327.SH` | 从容大模型 |
| 拓尔思 | `300229.SZ` | 拓天行业模型 |

这 5 家 `role=member`、`evidence=pending`、`has_quote=true`。`evidence_ref` 统一写「公开模型发布（X）；2026 年报未单列模型收入，待核」，不把模型发布当成主营收入证据。

### 3.3 中国港股模型（5 家，`reference`）

| 主体 | 代码 | 模型 | 本节点核对上市日 |
| --- | --- | --- | --- |
| 商汤 | `00020.HK` | 日日新 | 已上市（未记日期） |
| 百度 | `09888.HK` | 文心 | 已上市（未记日期） |
| 腾讯 | `00700.HK` | 混元 | 已上市（未记日期） |
| 智谱 | `02513.HK` | GLM 系列 | 2026-01-08 |
| MiniMax | `00100.HK` | 海螺 AI / abab | 2026-01-09 |

智谱、MiniMax 原按「未上市基础模型」记 `UNLISTED`。2026-12-30 核对港交所披露后更正：智谱 2026-01-08 主板上市（`02513.HK`），MiniMax 2026-01-09 上市（`00100.HK`，简称 `MINIMAX-W`）。两条记录改为 `market=HK`、`model_group=listed_hk`、`has_quote=false`，标签显示「境外上市/参考」，不再显示「未上市/参考」。

### 3.4 全球一线实验室（未上市，3 家，`reference`）

OpenAI（GPT，2026-06 提交保密 S-1，未上市）、Mistral AI（Mistral，法国，2026 明确不上市）、Cohere（Command，加拿大，无 IPO 申报）。

### 3.5 全球上市模型与平台（6 家，`reference`）

| 主体 | 代码 | 模型 | 上市状态 |
| --- | --- | --- | --- |
| Anthropic | `ANT.US` | Claude 系列 | 2026-11-19 纳斯达克上市 |
| xAI（SpaceX） | `SPCX.US` | Grok 系列 | xAI 2026-02-02 成为 SpaceX 全资子公司；SpaceX 2026-06 上市 |
| Microsoft | `MSFT.US` | Phi / Azure OpenAI | 已上市 |
| Alphabet | `GOOGL.US` | Gemini / DeepMind | 已上市 |
| Meta | `META.US` | Llama 系列 | 已上市 |
| Amazon | `AMZN.US` | Nova / Bedrock | 已上市 |

### 3.6 境外模型上市状态复核（2026-12-30）

| 主体 | 结论 | 处理 |
| --- | --- | --- |
| Anthropic | 2026-11-19 纳斯达克上市，代码 `ANT` | 从未上市实验室移入全球上市组，`symbol=ANT.US` |
| xAI | 自身不单独上市，2026-02-02 被 SpaceX 全资收购；SpaceX 2026-06 上市 `SPCX` | 按上市母公司归组，`symbol=SPCX.US`，名称标「xAI（SpaceX）」 |
| OpenAI | 2026-06 提交保密 S-1，未上市 | 保留未上市实验室 |
| Mistral AI | 截至 2026-12 仍为私人公司，CEO 明确 2026 不上市 | 保留未上市实验室 |
| Cohere | 截至 2026-12 无 IPO 申报 | 保留未上市实验室 |
| Microsoft / Alphabet / Meta / Amazon | 均已上市 | 留在全球上市组 |

分组数量由「未上市 5 / 上市平台 4」变成「未上市 3 / 上市模型与平台 6」，模型节点仍 24 家。

### 3.6 边界与排除

- NVIDIA 已在 `up/chip`，不重复挂模型节点。
- Apple 属应用/终端，Tesla 不是通用大模型，Perplexity、Character.AI 属应用层，Hugging Face 是生态平台，Stability AI、Midjourney 是图像生成，均不纳入。
- 阿里 `09988.HK` 已在 `down/idc`，不重复挂模型节点。
- Naver、NTT 作为第二批区域龙头；AI21、Aleph Alpha、Databricks 列为候补观察，暂不写入。

## 4. 配置与后端

### 4.1 配置

- 版本：`v0.3.6` → `v0.4.2`；`updated_at=2026-12-30`（`v0.4.1` 为智谱/MiniMax 港股上市口径，`v0.4.2` 为 Anthropic/xAI 境外上市口径）。
- 节点：12 → 13；公司记录：820 → 842。
- 新增 22 条，另复用迁移 2 条（见下），模型节点合计 24 条。

`MSFT.US`、`AMZN.US` 原先作为 `reference` 挂在 `down/idc`。直接新增会触发重复校验：

```
AssertionError: duplicate existing: {'AMZN.US', 'MSFT.US'}
```

处理方式是迁移而不是复制：把两条记录从 `down/idc` 移到 `down/model`，补 `model_group=listed_platform`、`model_name`、`region=US`、`rank`，更新 `evidence_ref`；云/IDC 属性保留在说明文字里。`down/idc` 由 40 条降为 38 条。

### 4.2 后端读模型

`backend/app/services/industry_chain.py`：

- `_company_brief(row)`：统一公司卡片字段 `symbol/name/role/evidence/has_quote/market/model_group/model_name/region/sangao/sangao_label`。
- `_top_groups(rows, specs)`：按节点 `model_groups` 分桶，按 `rank`、角色、`symbol` 排序，每组最多 5 条，返回 `{key,label,count,items}`。
- `build_board`：节点输出增加 `top_groups`，`top_companies` 改用 `_company_brief` 并带 `has_quote`。
- `get_company`：成员关系补 `model_group/model_name/region`。
- `list_companies`：原有 `{**c}` 透传，模型分组字段自动带出。

分组总数与节点公司数一致：

| 组 | 数量 | 前端展示 |
| --- | --- | --- |
| 中国基础模型 | 5 | 全部 |
| 中国上市模型 | 5 | 全部 |
| 中国港股模型 | 5 | 全部 |
| 全球一线实验室（未上市） | 3 | 全部 |
| 全球上市模型与平台 | 6 | 前 5 条 + 「另有 1 家，见公司池」 |
| 合计 | 24 | |

## 5. 前端

`frontend/src/lib/api.ts` 新增 `IndustryChainCompanyBrief`、`IndustryChainTopGroup`；`IndustryChainNodeRow.top_companies` 改为 brief 类型并加 `top_groups`；公司行与成员关系补模型字段。

`frontend/src/pages/IndustryChainEmbodied.tsx`：

- `CompanyBriefRow`：`has_quote=false` 时按钮 `disabled`，title 按主体性质提示「未上市 / 境外上市 / 无行情」；正常行保留证据点、证据文字与龙头徽标。
- `NodeBox`：节点有 `top_groups` 时卡片加宽到 `w-[360px]`，两组网格；五组时最后一组 `col-span-2`。每组显示组名、组内总数、前 5 条、超出提示。无分组时保持原 `top_companies` 列表。
- 模型节点底部统计改为「共 24 家（成员 5 · 参考 19）」，普通节点仍是「共 N 家（另海外参考 M）」。
- `CompanyTable`：`has_quote=false` 的名称按钮禁用，并按市场显示三种标签：大模型基础实验室「未上市/参考」、港股/美股/日韩台欧「境外上市/参考」、其余「无行情/参考」；覆盖模型节点与原有海外供应商记录。
- 主组件 `openCompany` 统一拦截 `has_quote=false`，NodeBox / BomView / BubbleView 都不再打开空个股弹窗。
- `openPool`：目标节点有 `top_groups` 时自动把「研究口径」切到「含海外」，让「共 24 家」点进公司池仍是 24 条，而不是默认「仅 A 股」只剩 5 条；普通节点仍回到「仅 A 股」，与卡片「共 N 家」口径一致。

无行情标签按主体性质拆分，不再一律叫「未上市」：

| 判断 | 标签 | 说明 |
| --- | --- | --- |
| `model_group` 为 `frontier_cn` / `frontier_global` | 未上市/参考 | DeepSeek、OpenAI 等基础模型实验室，确实未上市 |
| `market` 为 HK/US/JP/KR/TW/EU 等非 A 股市场 | 境外上市/参考 | 商汤、Anthropic、Microsoft、NVIDIA 等已上市，只是本系统无 A 股行情 |
| `market=UNLISTED` 的其他记录 | 无行情/参考 | 已退市、被收购或无法确认上市状态，不冒充未上市 |

## 6. 测试与验收

后端：

```bash
cd backend
.venv/bin/python -m pytest tests/test_industry_chain.py -q
# 19 passed
```

新增/调整：

- `test_ai_compute_chain_registered`：节点数 12 → 13。
- `test_ai_compute_model_node_groups_and_no_quote`：模型节点 `sangao_scope=na`；五组；`frontier_cn=5`、`listed_hk=5`、`frontier_global=3`、`listed_platform=6`；`sum(count)=24`；每组 `items<=5`；组内 `model_group` 一致；`reference` 的 `has_quote=False`；A 股 `has_quote=True`；`02513.HK/00100.HK` 归港股组；`ANT.US/SPCX.US` 归全球上市组；`ZHIPUAI/MINIMAX/ANTHROPIC/XAI` 旧代号已消失；`OPENAI` 留在未上市组；`down/model` 共 24 条；`MSFT.US/AMZN.US` 不再在 `down/idc`。
- `test_available_chains_lists_main_data`：仓库已有 `power.json`，原断言只列 `embodied/ai_compute` 会失败，改为 `{"embodied","ai_compute","power"}`。这是测试基线维护。

前端与部署：

```bash
cd frontend && npm run build
cd .. && ./scripts/local_deploy.sh --fe-only
```

页面实测（`https://beta.lazhuzai.com/industry-chain/ai_compute`）：

- 头部：`v0.4.2`、`13 个环节`、`842 个标的`、`A/港股上市 373`、`公司池 355`；Anthropic/xAI 属美股参考，不计入 A/港股上市数。
- 下游 3 环节 104 条；模型节点显示「大模型与算力需求 24 家」。
- 五组卡片正常：中国基础模型 5、中国上市模型 5、中国港股模型 5、全球未上市实验室 3、全球上市模型与平台 6；智谱 `02513.HK`、MiniMax `00100.HK` 在港股组，Anthropic `ANT.US`、xAI `SPCX.US` 在全球上市组。
- 点击「共 24 家 · 看公司池」，抽屉标题「共 24 条」，研究口径显示「含海外」，A 股 5 家 + 参考 19 家都在列表内。
- 环节三高排序中，模型节点显示「不适用 / 5 / 24」，不参与真三高、准三高排名。

## 7. 已知限制与后续

1. **模型收入口径仍缺。** A 股 5 家只能 `pending`；等年报/半年报单列模型收入或发布可核对的经营数据后，再逐条升级，不能用发布会口径替代财务证据。
2. **模型节点不进入权重迁移带。** 需求侧不适合按供给权重分档；若后续要看「模型需求→算力消耗」的弹性，应单独做需求侧视图，而不是塞进现有迁移带。
3. **海外名单未穷尽。** Naver、NTT、AI21、Aleph Alpha、Databricks 为候选；下一批按「是否有独立基础模型 + 是否可核对」两条标准补，不按市值或知名度凑数。
4. **上市状态要定期复核。** 智谱、MiniMax、Anthropic 的漏标说明模型公司 IPO 节奏快；后续按季度核对港交所/交易所披露，新增上市就把 `market/model_group` 从 `UNLISTED/frontier_*` 改为对应市场；被上市公司收购的（如 xAI 并入 SpaceX），按上市母公司归组并注明关系，不能继续标「未上市」。
