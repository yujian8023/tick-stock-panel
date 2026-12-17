# 具身智能产业链主数据说明与变更记录

配套方案：[`docs/industry-chain-research-plan.md`](../industry-chain-research-plan.md)（v4）。
信息架构与内容补齐规划：[`docs/industry-chain-module-ia.md`](../industry-chain-module-ia.md)（v7，第七节列出未做要素的补齐顺序）。
主数据：[`embodied.json`](./embodied.json)。校验：`python3 scripts/validate_industry_chain.py`。

## 一、当前状态（v0.4.0，2026-12-17）

- 环节 14 个（上游 7 / 中游 3 / 下游 4），供应链边 19 条。
- 标的记录 93 条，去重后 84 个（A 股 67 / 港股 3 / 日股 6 / 欧股 3 / 美股 5 / 未上市 9）。
- 证据：A 股 67 条已全部用东财 F10 主营构成核验，人工复核分级 **solid 32 / pending 27 / concept 8**（solid 占 48%）。
- 校验结果：PASS（0 error）；6 条 2025 年报口径记录触发 180 天过期告警，属真实的"数据未更新"提示。
- v0.3.0 新增：两种视图（`views: ["tier", "bom"]`）、7 层 BOM 分组（`bom_layers`）、每环节研究口径三字段（`moat` / `substitution` / `verify`，全部标记 `draft_fields` 待校）。
- v0.4.0 新增：三高口径（毛利/净利/增速，阈值 50/25/20）与三档分级、`body_parts` 10 部位映射（第三视图 `body`）、看板透出 `sangao` / `sangao_thresholds` / `body_parts`。

## 二、口径

| 项 | 口径 |
| --- | --- |
| 环节归属 | 人工定义，一家公司只能有一个主环节（`role != related`）；跨环节用 `role=related` |
| 证据等级 | `solid` 主营首位即本环节且占比可指认；`pending` 有业务/公告线索但主营未单独披露或口径未细分；`concept` 仅题材关联；`reference` 海外/未上市参考 |
| 行情范围 | 只有 A 股 `has_quote=true`；港股、海外、未上市一律 `false`，不参与任何聚合评分 |
| 代码格式 | A 股 `600519.SH`、港股 `09880.HK`；海外/未上市用 `NAME.MARKET` 可读 ID，不做代码校验 |
| 环节分数 | `moat_score` 为人工草案（0–100），仅用于卡片排序，P0 不对外称"评分" |
| 概念板块 | 只用于漏项召回，**不**作为公司池或归类依据 |

## 三、文件

| 文件 | 作用 | 是否手改 |
| --- | --- | --- |
| `backend/app/configs/industry_chains/embodied.json` | 主数据：环节、边、公司、证据等级（随镜像发布） | 手改，改后必须过校验 |
| `embodied.main_business.json` | 东财 F10 主营构成原始抓取结果（含经营范围、失败清单、抓取时间） | 否，脚本生成 |
| `embodied.evidence.patch.json` | 机器建议 + 人工复核结论（`suggested_evidence`/`final_evidence`/`review_note`） | 复核时可改 `final_evidence` |
| `embodied.notes.md` | 本文档：口径、规则、待办、变更记录 | 手改 |
| `backend/app/services/industry_chain.py` | 看板服务：主数据加载、行情摘要、环节聚合、公司池 | 手改 |
| `backend/app/api/industry_chain.py` | API：board / companies / company 三个端点 | 手改 |
| `frontend/src/pages/IndustryChainEmbodied.tsx` | 看板页：三层环节卡 + 公司池表格 + 抽屉 | 手改 |

## 四、部署与验证（与蜡烛仔同容器）

蜡烛仔本身就是 Docker 单容器（镜像 `tsp-secondary:dev`，容器 `tsp`，`127.0.0.1:3018`），后端代码与前端 `dist` 都在镜像里，数据卷为 `/app/data`（主机 `tsp-data`）。所以产业链模块随镜像一起部署，**不需要另建环境**；唯一限制是改代码要 rebuild 才生效。

容器内有完整依赖（`uv run` + polars 1.44.1），可直接验证脚本与接口：

```bash
# 把主数据与脚本送进容器临时目录后校验（不重启服务）
docker exec tsp mkdir -p /tmp/chain
tar -cf - configs/industry_chains scripts/validate_industry_chain.py | docker exec -i tsp tar -C /tmp/chain -xf -
docker exec tsp sh -lc 'cd /tmp/chain && uv run --project /app python scripts/validate_industry_chain.py \
  --instruments /app/data/instruments/instruments.parquet'
```

2026-12-17 实测：PASS，67 条 A 股记录代码全部存在；仅保留 6 条报告期过期告警。

接口冒烟（同镜像临时容器，不重启在跑的实例）：

```bash
docker run --rm -v "$PWD/backend/app:/app/app" -v /path/to/tsp-data:/app/data -e DATA_DIR=/app/data \
  --entrypoint sh tsp-secondary:dev -c 'cd /app && uv run --with pytest pytest tests/test_industry_chain.py -q'
```

实测 8 passed；`/board` 89ms、`/companies` 69ms，14 个环节全部有行情聚合。

## 五、脚本

**校验** `scripts/validate_industry_chain.py`（纯标准库，标的不依赖后端环境）

1. 顶层字段齐全，`node_id` 唯一，边两端节点存在，边不重复。
2. 节点 `tier`/`localization` 枚举合法，`moat_score` 0–100，`order`/`level` 为整数。
3. 公司必填 `symbol/name/node_id/role/evidence/evidence_ref/market`，枚举合法。
4. 代码格式：A 股 6 位 + `.SH/.SZ/.BJ`，港股 5 位 + `.HK`。
5. `has_quote`：A 股必须 true，非 A/HK 必须 false。
6. 主环节唯一：同一标的多条非 `related` 记录即报错；同一标的同一环节不得重复。
7. `report_date` 超过 180 天告警；A 股证据来源覆盖率 <80% 告警；环节无 A 股标的告警。
8. 可选：`--instruments` 核对代码是否在标的表；缺 polars 或文件不存在则跳过并告警。

```bash
python3 scripts/validate_industry_chain.py
python3 scripts/validate_industry_chain.py --instruments ../tsp-data/instruments/instruments.parquet
python3 scripts/validate_industry_chain.py --json
```

**取证** `scripts/fetch_main_business.py`（东财 F10，按产品口径优先，失败重试 2 次）

```bash
python3 scripts/fetch_main_business.py                 # 全量 A 股，约 40s
python3 scripts/fetch_main_business.py --only 688017.SH
```

机器建议只作参考：关键词命中会漏掉"减速机/齿轴/丝杠副"等同义口径，也会把主营不相关的题材股误判为 solid，所以 `suggested_evidence` 必须人工复核后才写入 `embodied.json`。

## 六、复核要点（本轮踩到的）

- 名称对不上：国茂股份主营是"减速机"（通用工业减速机），机器按"减速器"匹配不到；人工定为 `pending`，因机器人用谐波/RV 不是其主营。
- 口径太粗：晶晨"销售商品 99.9%"、寒武纪"云端产品线 100%"，无法指认到本环节，定 `pending`。
- 题材与主营分离：三花/拓普主营仍是制冷件与内饰件，机器人执行器未单独披露 → `pending`（有公告线索，不是 solid）；九号公司首位是电动两轮车 → `concept`。
- 环节同名不等于相关：埃斯顿、拓斯达主营是工业机器人，归 `mid/humanoid` 只能 `pending`，`down/industrial` 才是 `solid`。

## 七、待办（按 P0 顺序）

1. ~~代码存在性校验~~ 已完成（2026-12-17）：在部署容器 `tsp` 内跑 `--instruments`，67 条 A 股记录代码全部命中标的表。验证方式见下节。
2. **季度刷新**：每季重跑 `fetch_main_business.py`，对比 `final_evidence`，主管业务变化时降级并留痕。
3. **漏项审计**（S0-2）：概念快照 `ext_gn_em` 差集，输出"可能漏项"清单，人工判定。
4. **笔记存储**（S2-2）：租户 JSON，自动保存；当前页面只读，不支持写备注。
5. **联调验收**（S4-1）：重新构建镜像后抽查 20 家环节归属、首屏耗时、菜单入口。

## 八、变更记录

### 2026-12-17（页面）

- 新增 `frontend/src/pages/IndustryChainEmbodied.tsx`：上游/中游/下游三层环节卡（今日与 20 日中位、真料/待验/概念计数）、公司池表格（证据来源可悬停）、证据与排序筛选、分页、点击名称打开 `StockPreviewDialog`。
- 菜单「产业链研究」落在「行情分析」组，路由 `/industry-chain/embodied`；`api.ts` 增加三个方法与类型，`queryKeys.ts` 增加两个 key。
- `npx tsc -b` 通过；`vite build` 13.45s 成功（仅既有 chunk 体积警告）。

### 2026-12-17（服务与 API）

- 新增 `backend/app/services/industry_chain.py`：主数据缓存、行情摘要（1/5/20/60 日）、环节中位数聚合、公司池筛选排序分页。
- 行情读取改为直读最近 61 个 `kline_daily` 分区（polars）：board 7.1s → 89ms；DuckDB 视图保留为回退。
- 修复排序：`reverse` 会把无行情记录翻到第一屏，改为「有值段先排、空值段固定尾部」。
- 新增 `backend/app/api/industry_chain.py` 并在 `main.py` 注册：`/{chain_id}/board`、`/{chain_id}/companies`、`/{chain_id}/company/{symbol}`。
- 主数据迁入 `backend/app/configs/industry_chains/embodied.json`（镜像内发布），数据卷 `${DATA_DIR}/industry_chains/embodied.json` 可覆盖，季度更新不必重建镜像。
- 新增 `backend/tests/test_industry_chain.py`：8 条用例，容器内 `pytest` 全绿。

### 2026-12-17 v0.3.0：多链 + 双视图 + 口径审计

- 主数据升 v0.3.0：新增文件级 `views: ["tier", "bom"]`、`chain_tier: "main"`、`draft_fields`；新增 `bom_layers` 7 层（L1 感知层 → L2 末端执行 → L3 关节核心件 → L4 关节总成与结构 → L5 控制与算力 → L6 整机 → L7 场景落地），14 个环节全部有归属、无重复。
- 14 个环节各加三个研究口径字段：`moat`（卡点一句）、`substitution.stage`（partial / early / full）+ `note`、`verify`（怎么验证一句）。属助手起草的定性判断，标 `draft_fields`，前端显示「待校」角标，待用户过一遍再定稿。
- 服务层改多链：`available_chains()` 只认 `<chain_id>.json` 且走 ID 白名单正则；`load_chain()` / `build_board(chain_id=)` / `list_companies` / `get_company` 全部带链 ID；主数据缺失时抛 `FileNotFoundError` 而不是静默回落。
- 新增 `build_audit()`：四桶「待补主营 / 无行情 / 概念级 / 披露过期」，只做事实分类不打分；每桶明细限 8 条、计数取全量。
- API 新增 `GET /api/industry-chain/chains`（链库）与 `GET /api/industry-chain/{chain_id}/audit`；`_check_chain` 由硬编码 `embodied` 改为「文件存在 + 正则白名单」。
- 前端：视图切换「三层全景 / 单机 BOM」（BOM 复用同一份环节盒，按 `bom_layers` 纵向排）；审计条点数字展开前 8 条、点名字直接开个股抽屉；选中环节时公司池上方出现「卡点 / 替代阶段 / 怎么验证」三栏；路由拆成 `/industry-chain`（链库：已接入 + 规划中）与 `/industry-chain/:chainId`（看板），菜单入口指向链库。
- 测试 8 → 13 条：新增视图与 BOM 透出、BOM 无行情仍分组、审计桶为事实分类、链库只列主数据、未知链报错。
- 验收（beta）：链库页 1 张「已接入」卡 + 3 张「规划中」卡；具身智能看板三层全景、单机 BOM、审计条展开、环节选中后三栏口径均正常。
- 文案调整：侧边栏菜单与页面标题由「产业链研究」改为「产业研究」（路由 `/industry-chain` 与模块名不变，便于后续放非链研究的产业内容）。

### 2026-12-17 页面 v5：全景链路改版
- 原因：原「三层卡片网格」只表达并列环节，看不出零部件 → 本体 → 场景的链条方向。
- 参考 `http://ainiusq.com/niuplus0/` 的全景图结构：三段色带 + 层内环节盒横排 + 盒内挂公司名单 + 层间箭头。
- 新布局：概览卡（汇总 + 证据四级怎么读 / 本链口径 / 已知缺口）→ 14 个环节索引 chip → 三层轨道（上游 7 / 中游 3 / 下游 4，横向滚动，盒宽 262px）→ 公司池。
- 环节盒内容：环节名 + 国产化标签 + 定位语 + 今日/20 日中位 + 有行情数 + 证据构成（真料/待验/概念/参考，圆点配色）+ 前 5 家公司（点开个股抽屉）+「共 N 家 · 看公司池」。
- 跨层箭头只标真实供应关系条数（up→mid 6 条、mid→down 由 `edges` 统计），同层用 `›` 表示并列，避免把并列环节画成先后工序。
- 视觉细节：盒宽 252px，company chip 名称 `min-w-0 truncate` + 证据字 `shrink-0` 防溢出；层内超过 3 个环节时标题右侧提示「左右滑动」；盒间 `›` 与层间 `↓` 区分同层并列与跨层流转。
- 保留原有交互：点环节切公司池并滚动到位、证据/排序筛选、分页、个股抽屉。

### 2026-12-17 交互优化 v2：公司池改为右侧常驻抽屉（B 方案作废）

- B 方案（定高池 + 只筛选不滚动）实测仍不行：公司池还在页面流最下方，全景在上、池子在下，看下方应用场景时池子在视口外，点不到也看不到，等于把「上下分离」换了个形式。
- 改为抽屉：`PoolDrawer`，`fixed right-3 top-14 bottom-3 w-[452px]`，独立滚动，`z-30`。页面滚动时它不动，链条与名单真正同屏。
- 触发关系：点环节 chip / 部位卡 / 三高排序表 / 盒底「共 N 家」→ 开抽屉并筛到该环节；盒标题只切高亮（`toggleNode`），不弹抽屉；页头「公司池 N」随时开关；抽屉右上「看全链」= 取消环节筛选。
- 抽屉内：证据三级 + 三高/毛利/增速/行情排序 + 「研究口径」折叠（卡点/替代阶段/怎么验证，默认收起）+ 紧凑表（同环节时隐藏「环节」列与「证据来源」列，全部池时恢复环节列）+ 分页；点公司名直接弹个股。
- 页面流里的公司池整块删除，页高 3169 → 2177；回执条保留（已筛 X · N 条 · 三高分布 · 取消），「看名单」按钮仅在抽屉关闭时出现。
- 代价与遗留：抽屉 452px 会盖住内容右侧约一半，环节三高排序表右列被遮；可选做法是抽屉打开时给内容加 `pr`，或让抽屉可拖宽/收起成窄条，待定。

### 2026-12-17 交互优化：点环节不再把人从全景里弹走

- 问题：视口可视高约 774px、整页 3169px，全景约 1000px，点环节 chip 直接滚到公司池等于把全景整片推出屏幕，回看要手动滚回来。
- 改法（B 方案）：chip / 部位卡 / BOM 盒标题 / 三高排序表点环节只切筛选，不动滚动；公司池表格改 `max-h-[320px]` 内部滚动 + `sticky` 表头（`bg-surface` 实色，避免与行重叠）。
- 筛选回执：选中环节后在环节索引下方出条「已筛 X · N 条 · 真三高 a · 准三高 b ✕取消 / 看公司池↓」，不跳页也能确认筛了谁。
- 只有「共 N 家 · 看公司池」与回执里的「看公司池」才滚动，且用 `block: 'center'`，池子上下都留上下文（实测池高 385、视口 774，滚动后完整可见）。
- 顺带修：`bg-panel` 在 tailwind 里没有定义（`panel` 未映射），一直是透明类；表头改用已定义的 `bg-surface`，卡片其余部分暂不动。
- 遗留：环节三高排序表夹在全景与公司池之间（约 450px），是「滚到池子后看不到全景」的第二个原因；是否把排序表移到池子下方或折叠，待定。

### 2026-12-17 v0.4.0 三高 + 部位图（补 P1–P3）

- 主数据：`version` → `0.4.0`，`views` → `["tier","bom","body"]`，新增 `body_parts`（10 部位，含编号、说明、映射环节、SVG 坐标）。
- 部位映射按「一个部位挂哪几个环节」人工定：头部总成 → 传感器 + 芯片；关节电机与控制 → 电机 + 运动控制；执行器/结构件/轻量化 → 关节模组与结构件；灵巧手 → 灵巧手；传感器 → 传感器；减速器 → 减速器；丝杠/轴承 → 丝杠与轴承。每部位只挂已有环节，不新造环节。
- 新增 `backend/app/services/industry_sangao.py`：阈值常量 `50 / 25 / 20`；档位 `true3`（三项全过）/ `quasi2`（过两项）/ `single1`（过一项）/ `fail0`（有数据全不过）/ `none`（无财务）；`gaps` 逐项写清「缺什么、差多少」，不填 0 冒充数据。
- `industry_chain.py`：看板注入三高，`summary`/`node`/`top_companies`/`company` 全带 `sangao`；新增 4 个排序值（`sangao`/`gross_margin`/`net_margin`/`revenue_yoy`），排序改稳定排序（先角色再主键），同分不乱序。
- 前端四视图：三层全景 / 单机 BOM / 部位图 / 三高气泡；新增「环节三高排序表」（真三高、准三高、毛利过线、净利过线、增速过线、有财务/全部）。
- 页面边界：涨跌默认不显示，排序默认按三高，只有点「显示行情」才出现收盘/今日/5 日/20 日/20 日均额列。研究口径优先于行情。
- 测试：新增三高档位与「看板透出三高/部位」两条，全量 15 passed；旧断言 `views == ["tier","bom"]` 改为子集断言。
- 未做 P4（整机厂 × 关键件供应关系）：缺公开可核对的定点/供货证据，先不编造，待抓到公告或供应商披露后再补。

### 2026-12-17 公司池「按标的合并」

- 问题：公司池按「标的 × 环节」出账，拓斯达一次占 3 行（工业制造 / 四足·协作·移动 / 本体），容易被读成公司数量变多；93 条 ≠ 84 家。
- 后端：`list_companies` 加 `group=node|symbol`（默认 node）。`_group_by_symbol` 折行规则：
  - 角色取最强（leader > member > related > reference），顶层 `node_*` 跟主归属走，`evidence_ref` 同步主归属；
  - 证据取最弱（solid > pending > concept > reference 里最后者），聚合行不因某环节是真料就整体升级；
  - 档位不一致时打 `evidence_mixed`，行内保留 `nodes[]` 全量归属与 `node_count`；
  - 行情与三高是标的级，聚合前后一致；分页按去重后的标的计。
- 前端：抽屉筛选栏加「按标的合并」开关（默认关，尊重「按环节看供应链位置」的默认视角）。开启后行数 93 → 84，名称后出现「N 环节」小标，环节列显示前两个环节 chip + `+N`（hover 看全），证据列多档时标「多档」，hover 显示各环节档位。
- 测试：新增 `test_list_group_by_symbol_merges_memberships`、`test_list_group_by_symbol_keeps_filters`，全量 17 passed。
- 验收：beta 抽屉开合并 → 「全部公司池 共 84 条」、分页 3 页；鸣志电器显示「2 环节」「电机与驱动 / 灵巧手与末端执行器」「概念 · 多档」；关掉合并恢复 93 条。
- 口径说明：合并只改呈现粒度，不改证据与三高判定；多环节不代表更强，弱档仍按弱档显示。

### 2026-12-17 公司池抽屉可收起

- 问题：抽屉固定 452px，打开后遮住内容右侧约一半，环节三高排序表右列（有财务 / 全部）被压，看表要来回开关。
- 做法：`PoolDrawer` 内加 `collapsed` 状态。标题栏「>」收起，右侧留下 44px 竖条（箭头 / 竖排「公司池」+ 条数 + 竖排当前环节名），点竖条恢复展开；筛选、排序、页码状态全部保留，不重新请求。
- 交互取舍：收起是用户主动意图，点其它环节只更新竖条上的环节名，不自动弹回大抽屉，避免再次打断看表；要看名单点竖条即可。
- 未做：抽屉拖拽改宽、内容区动态留白（会挤压宽表横向滚动），仍保持定宽。

### 2026-12-17 v0.4.1 部位图换真实图片

- 起因：SVG 线稿太抽象，看不出「哪个零件装在哪」。改用写实人形机器人全身正面图（`frontend/public/embodied/body.png`，1672×2508，268KB）+ 百分比点位标注。
- 前端 `BodyView`：`<img>` 撑满 `aspect-[2/3]` 容器（320px 宽，与图片同比例，`object-cover` 不裁切），10 个编号圆点用 `left/top` 百分比绝对定位，直径 24px；未选中半透明黑底 + 天蓝描边，选中蓝底 + 下挂部位名标签；底部渐隐 + 「人形机器人示意 · 点位对应右侧编号」小字。
- 坐标重标：10 个 `body_parts` 的 `x/y` 从旧 SVG 口径（100×100 相对 200×400 画布）改为按新照片实测的百分比，避免点位落在身体之外。
  - 1 头部总成 (48, 7)、6 传感器 (55, 12.5)、2 关节电机与控制 (41.5, 23.5)、3 执行器 (51, 28)、4 结构件 (51, 45)、5 灵巧手 (76, 58)、8 轻量化 (59.5, 50)、7 减速器 (45.5, 60.5)、9 丝杠 (58, 72)、10 轴承 (46.5, 79)。
  - 相邻点位保持 ≥5% 纵向或 ≥9% 横向间距，圆点不叠压。
- 验收：beta 部位图实拍图 + 10 点位全部落在对应身体部位；点「5 灵巧手」→ 抽屉「灵巧手与末端执行器 · 公司池 共 5 条」并回执条筛选，与旧交互一致。
- 口径不变：点位只做「部位 → 环节」导航，不引入新的评级或百分比；示意图为 AI 生成，仅作位置参照，不代表任何厂商真实机型。

### 2026-12-17 页面验收修复

- 线上 beta（`https://beta.lazhuzai.com/industry-chain/embodied`）验收：菜单入口、14 环节卡、公司池筛选（点卡→7 条）、排序（今日/20 日切换）、分页、个股抽屉（K 线 + 当日 OHLC 与表格一致）均正常。
- 修表格列宽挤压：「角色」「证据」在 1111px 视口被压成竖排两字，改为单元格 `nowrap` + 表宽 `min-w-[1040px]`，窄屏走横向滚动而非折字。
- 修环节卡证据计数不自洽：原先只显示真料/待验/概念，参考标的不计入导致「2+3+0≠7」；有参考标的时补显示「参考 N」。
- 遗留待评估：同一标的多环节会连续出现多行（如拓斯达 3 行），当前按「标的×环节」关系展示，未做去重聚合。

### 2026-12-17

- 确认部署形态：蜡烛仔为单容器 Docker，新增模块随镜像 rebuild 生效，无需独立环境。
- 容器内完成标的表校验：67 条 A 股记录代码全部命中，待办第 1 项关闭。
- 文档补充「部署与验证」一节与容器内校验命令。

### 2026-12-16 v0.2.0

- 新增 `scripts/fetch_main_business.py`：抓 59 家 A 股（67 条记录）东财 F10 主营构成，0 失败。
- 新增 `embodied.main_business.json`（原始数据）与 `embodied.evidence.patch.json`（机器建议 + 人工复核）。
- 主数据回填：`evidence` 由全 `pending` 变为 solid 32 / pending 27 / concept 8；`evidence_ref` 改为带报告期与占比的可核对文案。
- 校验仍 PASS；新增 6 条 180 天过期告警（仅 2025 年报口径的公司），属预期。

### 2026-12-16 v0.1.0

- 新建主数据：14 环节、19 条供应链边、93 条标的记录（84 个去重标的）。
- 新建 `scripts/validate_industry_chain.py`：8 类规则，纯标准库，标的表校验可降级。
- 口径决定：A 股证据先统一 `pending`，不把"看起来像"写成"真料"；海外/未上市只作位置参考，无行情。
- 已知差异：方案文档写"80–100 家"，本版为 84 个；缺口集中在需要公告核实的二线公司，不拿题材沾边标的凑数。

## 2026-12-17 层级文案迁到链数据

- `embodied.json` 新增 `tiers`（上游 · 核心零部件 / 中游 · 本体与系统 / 下游 · 应用场景，含 hint 与 flow），文案与原先前端常量逐字一致，页面上看不出变化。
- 目的是让 AI 算力等新链能用自己的层级名，前端 `TIERS` 常量只作缺省回退。版本号不变（0.4.1）。

## 2026-12-17 公司池抽屉表格贴边

- `CompanyTable` 的表格没有横向内间距，抽屉里「名称 / 代码」和数字直接顶到左边缘，读起来像被切掉。现在首列加 `pl-3`、末列加 `pr-3`，表头与数据行对齐；全页表格（看全链）同样生效。
