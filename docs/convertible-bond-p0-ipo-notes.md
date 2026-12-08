# 可转债 P0 打新助手 — 实现与验收记录（2026-12-08）

对应规划：`docs/convertible-bond-arbitrage-plan-2026-12.md`（v4）。本轮只做 P0（上市前打新助手），上市后三件套（折价雷达 / 双低榜单 / 条款日历）按规划留到 P1。

## 一、交付内容

**后端**

- `backend/app/services/convertible_bond.py`：抓 `https://www.jisilu.cn/webapi/cb/pre/`，TTL 10 分钟内存缓存 + 落盘 `data_dir/convertible_bond/ipo_latest.json`；抓取失败降级到快照并置 `stale=true`。派生字段包括百元含权、apply10、现价比转股价、抢权评分（40 现价比 + 25 含权 + 20 评级 + 15 小盘弹性）、正/负标签；`calc_parcel()` 按 `floor(股数/apply10)*10` 估算配售张数。
- `backend/app/api/convertible_bond.py`：5 条路由
  - `GET /api/convertible-bond/ipo`（stage / q / sort / order / refresh）
  - `GET /api/convertible-bond/ipo/summary`
  - `GET /api/convertible-bond/ipo/calc`
  - `POST /api/convertible-bond/ipo/refresh`（30 秒冷却）
  - `GET /api/convertible-bond/health`
- `backend/app/main.py`：注册 router，沿用全局 `auth_middleware`，未登录返回 401。

**前端**

- `frontend/src/lib/api.ts`：新增 `CbStage/CbProgressStep/CbIpoRow/CbIpoResponse/CbParcelCalc/CbHealth` 与 `api.cbIpo / cbIpoSummary / cbIpoCalc / cbIpoRefresh / cbHealth`。
- `frontend/src/pages/ConvertibleBondIpo.tsx`：六阶段漏斗（董事会预案 / 股东大会批准 / 交易所受理 / 上市委通过 / 同意注册 / 发行公告·申购）+ 可排序表格 + 右侧抢权测算抽屉。
- `frontend/src/components/Layout.tsx`：顶级分组「可转债」排在「行情分析」之后、「量化策略」之前，P0 只挂「打新助手」一个子项，不摆灰色占位。
- `frontend/src/components/BrandIcons.tsx`：新增 `IconConvertibleBond`（债面 + 转股箭头）。
- `frontend/src/router.tsx`：新增 lazy 路由 `/convertible-bond/ipo`，同步进 `CORE_ROUTE_PATHS`。

## 二、关键实现事实

- **待发券没有 `bond_id` / `bond_nm`**：74 条里只有已进入申购的 1 条（圣晖转债 113712）有，其余为 `bond_id=''`、`bond_nm=None`，但都有 `stock_id`/`stock_nm`。因此过滤条件改为 `(stock_id or bond_id) and (stock_nm or bond_nm)`，行键用 `bond_id` 或 `{stock_id}-{progress}`，展示名用 `bond_nm` 或 `{stock_nm}·待发行`。首版按 `bond_id` 过滤只拿到 1 条，就是踩了这个坑。
- **`progress_nm` 含 `<br>`**，需清洗后再展示；`progress_full` 是多行时间线，用于抽屉里的「发行流程」。
- **`pma_rt`（现价比转股价）由源直接给**，不需要本地用正股价/转股价重算，避免除权口径偏差。
- **`ration_rt`（股东配售率）只在已申购阶段有值**：本次 74 条里仅圣晖转债有（85.660），其余为 `None`，页面显示「—」。该值与同行的 `pma_rt` 数值相同属源数据巧合，非映射错误（已核对原始 JSON 字符串 `"85.660"` vs `"85.66"`）。

## 二·补、默认排序改为「发行进程」（2026-12-08 调整）

需求：页面默认按发行流程排序，越接近发行越靠前（董事会预案 → 股东大会批准 → 交易所受理 → 上市委通过 → 同意注册 → 发行公告·申购）。

- 后端：`row["stage_rank"]` 派生字段，`10→1 / 20→2 / 50→3 / 80→4 / 90→5 / N→6`；`/ipo` 的 `sort` 默认改 `stage_rank`，并兼容外部传 `sort=stage`。
- 阶段为主键、评分为次键：`sort=stage_rank` 时按 `(stage_rank, score)` 倒序，保证同阶段内评分高的在前，前后端口径一致。
- 前端：`SortField` 增加 `stage`，下拉首项「按发行进程排序」并设为默认；本地排序 key 为 `stage_rank * 100 + score`（N=600 段最前）。
- 验收：首行圣晖转债（发行公告·申购），其后同意注册 9 只（壹连 71.5 → 金海通 56.1），再交易所受理，列表尾部为董事会预案（锐捷网络 46），下拉默认显示「按发行进程排序」。
- 已知：上市委通过（80）当前 0 只，该档位仅占位排序；集思录阶段码里 80 即上市委通过、90 为同意注册。

## 三、验收记录（2026-12-08）

**数据层（容器内实测）**

- `total=74`，`applying=1`，阶段分布 `10:13 / 20:23 / 50:28 / 80:0 / 90:9 / N:1`。
- 评分头部：兆丰股份 75.0（pma 111.48、含权 20.00）、中瑞股份 74.7、蓝宇股份 74.2。

**页面层（内置浏览器，登录态）**

- 侧栏「可转债」分组位置正确，「打新助手」为唯一子项，图标与激活态正常。
- 页头：快照 2026-12-08 18:08 · 共 74 只 · 申购中 1 只；漏斗 13 / 23 / 28 / 0 / 9 / 1，与后端一致。
- 圣晖集成行：5.50 亿 / AA- / 66.460 转股价 / 56.93 正股价 / 85.66% / 含权 9.83 / apply10 182 / 登记日 2026-11-20 / 配售率 85.66% / 中签率 0.0009% / 单账户 0.0087 手 / 包销 0.27% / 评分 58，与集思录原始接口逐项一致。
- 阶段筛选：点「发行公告·申购」后列表收敛为 1 只，清除后恢复 74 只。
- 抢权测算（圣晖，默认 1820 股 / 转债 +20% / 正股 -3%）：配售 100 张、配售市值 10000 元、转债端 +2000 元、正股端 -3108.38 元、合计 **-1108.38 元**、盈亏平衡所需转债涨幅 **31.08%**。正股端按当前正股价 56.93 计价（1820 × 56.93 × 3% = 3108.38），与「负期望」结论自洽。
- 刷新：快照时间 18:08 → 18:11，仍 74 只，非 stale，说明 `POST /ipo/refresh` 真实抓取成功。

## 四、已知限制

- 数据源为单一接口（集思录待发页），实测偶发 `ConnectTimeout`；当前靠快照降级 + 前端「刷新」重试兜底，未接新浪/腾讯兜底（待发券无行情，兜底价值低）。
- 表格列较多（12 列），窄视口需横向滚动；阶段标签在窄列会折行。
- 抢权测算为线性近似：未计佣金、印花税、缴款占用与卖出滑点，正股端按当前价一次性计价，不含登记日前后分批建仓。
- 待发券展示名统一为「XX·待发行」，因为源在发行动告前不提供转债简称。

## 五、下一步

- P1：折价雷达（新浪实时价 + 本地转股价自算）、双低榜单（含评级过滤，规避美锦类双低陷阱）、条款日历（从 `adjust_tc` 解析门槛，做触发前计时器）。
- 待用户决策：YTM 中位数（需补票息字段）、转债等权指数是否入市场指标库（按既有偏好须先与上证指数回测顶底识别力）。
