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

- 数据源的主源仍是单一接口（集思录待发页），实测偶发 `ConnectTimeout`；已加登录态 cookie + 匿名回退 + 跨源备用（东财/同花顺）+ 快照四级降级，但备用源覆盖很窄（见第六节），不能等价替代集思录。
- 表格列较多（12 列），窄视口需横向滚动；阶段标签在窄列会折行。
- 抢权测算为线性近似：未计佣金、印花税、缴款占用与卖出滑点，正股端按当前价一次性计价，不含登记日前后分批建仓。
- 待发券展示名统一为「XX·待发行」，因为源在发行动告前不提供转债简称。

## 五、下一步

- P1：折价雷达（新浪实时价 + 本地转股价自算）、双低榜单（含评级过滤，规避美锦类双低陷阱）、条款日历（从 `adjust_tc` 解析门槛，做触发前计时器）。
- 待用户决策：YTM 中位数（需补票息字段）、转债等权指数是否入市场指标库（按既有偏好须先与上证指数回测顶底识别力）。

## 六、登录态 cookie 与备用源降级（2026-12-08）

### 6.1 登录态落地

- 凭据存放：`data_dir/convertible_bond/jisilu_cookie.txt`（容器内 `/app/data/convertible_bond/jisilu_cookie.txt`，目录 700 / 文件 600），整条 Cookie 头原文；也可用环境变量 `JISILU_COOKIE` 覆盖。
- 抓取时带 `Cookie` 头；若带 cookie 请求抛错（HTML/空数据/超时/非 200），自动去掉 cookie 重试匿名，`auth` 标记 `anonymous_after_cookie_fail`，不因登录态失效把整页拖挂。
- 管理接口（仅管理员，已加进 `_ADMIN_ONLY_WRITE_PREFIXES`）：
  - `POST|PUT /api/convertible-bond/ipo/cookie`，body `{"cookie": "name=value; name=value"}`，空串等于清除；
  - `DELETE /api/convertible-bond/ipo/cookie`；
  - `GET /api/convertible-bond/ipo/datasource` 返回当前源、auth、是否降级、cookie 是否配置。
- 写入 cookie 会主动清缓存，下次请求即用新登录态；`health` 增加 `source / auth / partial / cookie_configured`。
- **实测口径**：集思录 `webapi/cb/pre/` 登录与匿名返回**完全一致**（74 条、53 字段、74,577 字节），登录态对本接口没有字段增益，价值在于避开匿名限流与后续会员指标接口。别指望换 cookie 能拿到新字段。

### 6.2 降级链（任何一级失败都不补默认值）

1. 集思录 `webapi/cb/pre`（带 cookie，失败退匿名）；
2. 备用源：东财 `RPT_BOND_CB_LIST`（滤 `LISTING_DATE` 空 + 近 60 天）与同花顺 `ipo/kzz`（滤 `listing_date=0` + 近 60 天）按转债代码合并，东财为主、同花顺补申购码/配售码/中签率；
3. 有快照时与快照**拼接**：早期阶段（10/20/50/80/90）取快照，N 段取备用源，`partial=true` + `stale=true`，`coverage_note` 写清两层数据来源与时间；
4. 无快照则整页快照降级（`stale=true`）；再不行返回空 + `error`。

- 只有主源完整数据（`partial=false`）才落快照：降级态回写会污染"最近成功快照"的 `fetched_at`，实测踩到过，已修。
- 备用源结果缓存 20 分钟（打两个站点），主源仍 10 分钟。

### 6.3 备用源实测覆盖（关键限制，别高估）

- 东财 `RPT_BOND_CB_LIST`：分页 `pageSize=200` 共 6 页、约 1100 条历史转债，未上市只有 1 条（圣晖转债 113712）；字段可用 `ACTUAL_ISSUE_SCALE / INITIAL_TRANSFER_PRICE / RATING / PUBLIC_START_DATE / RECORD_DATE_SH`，无正股价与含权。
- 同花顺 `ipo/kzz`：975 条，`max(sub_date)=2026-11-23`，`listing_date=0` 仅 2 条，**未来申购 0 条**，也不含"同意注册未发行"的三联锻造。`price` 字段即初始转股价（66.460，与集思录一致，此前"同花顺无转股价"的结论有误）。
- 结论：备用源只能覆盖"已公告发行/待上市"这一段，董事会预案→同意注册这几档它给不出来（依赖集思录的公告人工整理）。所以备用源单独用只有 1 条，必须与快照拼接才可用。**没有等价替代源**。
- 另测两条死路：集思录经典版 `data/cbnew/pre/` 游客被跳会员页（HTTP 200 但内容是"请稍候→/setting/member/"）；东财/同花顺均无"预案阶段"报表。

### 6.4 顺带修掉的发版白屏

- 现象：部署后页面侧栏正常、主区空白；网络面板里旧 entry 去请求已被替换的旧 chunk，404。
- 原因：`/assets` 曾用 `Cache-Control: public, max-age=31536000, immutable`，但实测同一 chunk 文件名在两次构建间会复用（entry 内容未变时 hash 不变），它引用的下游 chunk 名已变；浏览器按 immutable 直接复用旧 entry，一年内不会自愈。
- 修法：`_HashedStaticFiles` 改 `Cache-Control: no-cache`（仍可缓存，每次带 ETag 校验，命中 304）。已缓存旧副本的浏览器仍需强刷一次。

### 6.5 验收

- 主源：`source=jisilu:webapi/cb/pre`、`auth=cookie`、74 只、阶段 13/23/28/0/9/1，页面头部显示「集思录待发页 · 登录态」，快照 20:02。
- 模拟故障（把 `_PRE_URL` 指向 404 路径 + 清冷却）：`source=backup:eastmoney+ths`、`partial=true`、`stale=true`、`total=74`、阶段分布不变、`snapshot_at` 正确、`coverage_note` 写明"N 段 1 条来自备用源 / 早期 73 条来自快照"。
- 备用源单测：`_fetch_backup()` 返回 1 条（圣晖），字段 5.50 亿 / AA- / 66.46 / 2026-11-23 / 754163 / 753163 / 0.00086775 全部正确。
- 缓存头：`curl -D` 确认 `/assets/*.js` 返回 `cache-control: no-cache`。

### 6.6 数据源标识只对管理员可见

数据源、登录态、降级原因属于运维信息，普通用户不需要也不该看到源名与内部细节：

- `ConvertibleBondIpo.tsx` 引入 `useIsAdmin()`，仅 `isAdmin === true` 时页头渲染「· 数据源 集思录待发页 / 备用源 东财+同花顺 · 登录态」；普通用户页头只有「待发转债全流程 + 抢权配售测算 · 收盘快照，日更」。
- 降级提示条分两套文案：管理员看 `coverage_note`（含源名、条数来源、快照时间）；普通用户看「部分待发数据暂未更新，当前列表可能不完整，请以交易所发行公告为准」，不含源名。
- 快照滞后提示同理，`data.error` 原始报错串只在管理员侧追加；普通用户只看中性文案。
- `isAdmin` 未解析出来（未登录/网络未返回）时按非管理员处理，不泄露细节。
- 验证：管理员会话强刷后页头仍显示「集思录待发页 · 登录态」，构建产物 `index-Dgjg_CQ_.js` 生效；普通用户视图未做账号级回归（需新建测试账号写生产库，未执行），逻辑为单一 `isAdmin === true` 守卫。
