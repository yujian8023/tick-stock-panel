# 连板梯队 · 短线打板增强方案（可验收）

日期：2026-12-04
状态：**P0 已实现并上线 beta（2026-12-04 盘后验证）**
范围：情绪条 / 卡片三指标 + 排序 / 概念龙头标记（三项 P0）
不在本期：分时封单曲线、9:25 竞价联动、游资席位、紧凑模式（首封时间/开板次数/涨停原因/封单额已由 §9 的 fuyao 方案解锁）

---

## 0. 一页结论

| # | 改动 | 落点 | 依赖 | 验收方式 |
|---|---|---|---|---|
| 1 | 顶部「打板情绪条」：涨停/炸板/断板、封板率、高度、晋级率（含分档）、昨日涨停今日溢价，全部带近 5 年分位 | `limit-ladder` 响应新增 `sentiment` 块；前端新增 `SentimentStrip` | `market_metrics`、`regime_history` 现成 | 数值基线 + 口径断言 |
| 2 | 卡片补流通市值/成交额/换手率，新增 4 种排序（封单/市值/成交额/换手率） | 行字段 + 前端排序菜单 | `float_shares`、`amount`、`turnover_rate` 现成 | 固定样本比对 + 排序顺序 |
| 3 | 概念龙头徽标（同概念最高板；平局看成交额） | 纯前端派生，不改接口 | 概念扩展字段 `ext_gn_ths.所属概念` | 指定概念的龙头名单 |

**§9 追加第四条（fuyao 实测后新增）**：用 `limit-up-pool / limit-break-pool` 直接补封单额、峰值封单、首封时间、开板次数、涨停原因，**不依赖 `DEPTH5_BATCH`**，建议与第 2 项同批做。

**前置阻塞（必须先知道）**：当前 `sealed_ready=false`，五档能力 `DEPTH5_BATCH` 缺失，depth5 目录不存在。封单量/封单额、真封/假封、封单监控全部空转。本期不解决它；「封单」排序改用 fuyao 封单额/流通市值，五档缺失不阻塞，`auto` 在无封单数据时回退小市值。**替代路径**：fuyao `limit-up-pool` 已能直接给封单额与峰值封单（§9），五档只剩「真封/假封」和盘口队列的价值。

**一个关键设计原则**：情绪条里的「实时值」和「分位」来自两套口径（梯队全 A vs market_metrics 收盘全 A），12-04 相差 3 家（39 vs 36）。因此**只展示分位、不并列展示历史原值**，并用「全市场」标签与筛选后的总览条明确区分。

---

## 1. 为什么是这三项：用 12-04 的数据说话

页面现在能回答「今天有几个板」，回答不了打板最关心的三件事：**今天该不该出手、打哪只、这只票的板硬不硬。**

2026-12-04 收盘实测（接口 + 本地数据核算）：

| 读数 | 数值 | 近 5 年分位 | 含义 |
|---|---|---|---|
| 涨停家数 | 39 | p26 | 数量不算少 |
| 炸板 / 断板 | 28 / 72 | — | 断板是涨停的 1.8 倍 |
| 封板率 | 58.2% | p13 | 承接很差 |
| 连板高度（非 ST） | 3 板 | p14 | 梯队被压扁 |
| 晋级率（昨涨停→今涨停） | 10/91 = 11.0% | p9 | 接力几乎不赚钱 |
| 首板→2 板 | 7/77 = 9.1% | — | 打首板次日溢价极低 |
| 2 板→3 板 | 3/12 = 25.0% | — | 唯一像样的档位 |
| 昨日涨停今日开盘溢价 | +1.73% | — | 高开 |
| 昨日涨停今日收盘涨跌（中位） | **-5.63%** | — | 高开低走 |
| 昨日涨停今日胜率 | 28.6% | — | 七成亏钱 |
| 昨日涨停今日收盘涨跌（均值） | -3.04% | — | **被 +20% 尾部抬高，仍以中位为准** |

结论：这是一个「数量在、钱不在」的退潮日。页面若只显示「涨停 39」，用户会以为情绪尚可；把封板率、晋级率、溢价中位数并排放在顶部，才能在第一眼做出「今天不打」的决定。均值 -3.04% 与中位数 -5.63% 的背离，也决定了溢价必须显示**中位数 + 胜率**，均值只做副指标。

---

## 2. 现状核对

### 2.1 代码位置

| 层 | 文件 | 说明 |
|---|---|---|
| 接口 | `backend/app/api/screener.py` → `limit_ladder()`（808 行起） | 读 enriched 日线，派生三状态，按 boards 分组 |
| 前端 | `frontend/src/pages/LimitUpLadder.tsx` | `StockCard` 226 行、`OverviewBar` 781 行、`sortLadderStocks` 943 行、`useQuery` 1546 行 |
| 类型/请求 | `frontend/src/lib/api.ts` | `LimitLadderStock` 1669 行、`limitLadder()` 3814 行 |
| 存储 | `frontend/src/lib/storage.ts` | `limit-ladder-*` 系列键 |
| 分位能力 | `backend/app/services/market_metrics.py` | `ROLL_WINDOW=1250`、`_pctile`、`_quantile`、`_signal` |
| 晋级/阶段 | `backend/app/services/market_phase.py`、`regime_history/part.parquet` | `promo_rate`、`first_board`、`ge2_count`、`phase` |

### 2.2 接口现状

`GET /api/screener/limit-ladder?as_of&direction&ext_columns`

行字段：`symbol, name, close, change_pct, boards, status, consecutive_limit_ups, sealed_status, sealed_vol, is_one_word` + 扩展列。

响应：`as_of, tiers[], counts, counts_raw, sealed_ready, sealed_age, sealed_counts*`。

### 2.3 数据可用性

| 需要的数据 | 现状 | 结论 |
|---|---|---|
| 流通股本 `float_shares` | instruments 5897 只，0 空值，85 只为 0（次新） | 可用；0 时回退总股本并标注 |
| 成交额 `amount` | enriched 存储列（元） | 可用 |
| 换手率 `turnover_rate` | enriched 存储列（%） | 可用 |
| 概念 | `ext_data/ext_gn_ths`，字段「所属概念」，分号分隔，139/139 覆盖 | 可用，**但页面默认未配置**（见 2.4b） |
| 行业 | `ext_hy_em` / `ext_hy_ths` | 可用 |
| 涨停/封板率/高度历史 | `market_metrics.parquet`，2005 起 | 可用，直接算分位 |
| 晋级率历史 | `regime_history.parquet` 的 `promo_rate`，5324 行 | 可用 |
| 阶段标签 | 同上 `phase`（EMA 平滑 + 连续确认） | 可用，注意滞后 |
| 五档封单 | 缺 `DEPTH5_BATCH`，`depth5` 无数据 | **不可用** |

### 2.4 已确认的四个坑

**a) 封单降级**
接口实测 `sealed_ready=false`、`sealed_counts={0,0,0}`，页面右上角「降级」。容器 `capabilities.json` 只有 `quote.by_symbol / kline.daily.by_symbol / kline.daily.batch`。所有依赖封单的功能都要有降级态。

**b) 概念字段默认没配**
实测传 `ext_columns=concept.concept,industry.industry` 返回行里没有概念字段；正确的配置 ID 是 `ext_gn_ths.所属概念`、`ext_hy_em.所属行业`。页面当前 `limit-ladder-ext-fields` 为空，所以卡片上看不到任何概念/行业标签，`概念/行业` 开关等于空转。龙头功能必须处理「未配置」并给出配置入口，不能静默不显示。

**c) 口径差异（39 vs 36）**
梯队口径 39 家涨停 = 非 ST 37 + ST 2（含 *ST瑞茂 6 板）；market_metrics/regime 口径 36 家、高度 3（不计 ST）。页面总览条默认关掉 ST 板块，只显示 37 家（3+7+27）。三个数字都对，但必须各自标注口径，不能混排。

**d) 均值失真**
昨日涨停今日收盘涨跌：均值 -3.04%、中位 -5.63%、最好 +20%、最差 -15.6%。均值被单只 +20% 抬高（-3.04% 对中位 -5.63%），打板决策必须看中位数与胜率。

### 2.5 口径对照表（写进 UI 文案）

| 位置 | 口径 | 12-04 值 |
|---|---|---|
| 情绪条 | 全市场，含 ST/北交，方向 up | 涨停 39 / 炸板 28 / 断板 72 |
| 总览条 | 受板块/状态开关影响 | 3 板 3 / 2 板 7 / 首板 27（ST 关闭） |
| 分位 | market_metrics 收盘序列，近 1250 交易日 | 涨停 p26、封板率 p13、高度 p14 |

---

## 3. 需求定义

### 3.1 情绪条 `SentimentStrip`

位置：页头（`PageHeader`）与 `CoverageNotice` 之间；`direction=down` 时隐藏。

一行 7 格（窄屏换行），从左到右：

```
┌ 全市场 · 收盘口径 ─────────────────────────────────────────────────────────────┐
│ 启动·2天 │ 涨停 39  p26 │ 封板率 58.2% p13 │ 高度 3板 p14 │ 晋级 11.0% p9 │ 溢价 -5.6% 胜28.6% │ 炸板28 断板72 │
│          │              │                  │ ST 6板      │ 1→2 9.1% 2→3 25% │ 开盘 +1.73%       │              │
└────────────────────────────────────────────────────────────────────────────────┘
```

| 格 | 主值 | 副值/角标 | 交互 |
|---|---|---|---|
| 阶段 | `启动` | 连续 2 天；hover 说明「EMA 平滑，可能滞后于原始读数」 | 点击跳 `/regime` |
| 涨停 | 39 | `p26` | 点击切到「涨停」筛选 |
| 封板率 | 58.2% | `p13` | hover 显示 `p10 56.3 / p50 70.1 / p90 79.6` |
| 高度 | 3 板 | `p14`；ST 6 板小字 | hover 显示 p10/p50/p90 |
| 晋级率 | 11.0% | `p9`；副行 `1→2 9.1% · 2→3 25.0%` | 点击展开分档明细（样本不足的档位灰显） |
| 溢价 | -5.6% | `胜 28.6%`；副行 `开盘 +1.73%` | hover 显示均值 -3.04%、样本 91、口径 |
| 炸板/断板 | 28 / 72 | 炸板数 ≥ 涨停数 50% 时标红 | 点击开启对应筛选 |

计算口径（后端实现，前端只渲染）：

```
limit_up = count(status == "limit_up")                 # 已做假涨停降级
broken   = count(status == "broken")                   # 含被降级的假涨停
failed   = count(status == "failed")
seal_rate = limit_up / (limit_up + broken) * 100       # 分母为 0 → null
height    = max(consecutive_limit_ups) where status=limit_up and name 不含 "ST"
height_st = 同上，但 name 含 "ST"
```

晋级率：

```
pool = 昨日 consecutive_limit_ups >= 1 且今日有成交(amount>0) 的股票
ok   = pool 中 status=limit_up 且 今日 consec == 昨日 consec + 1
rate = ok / pool * 100        # pool < 10 → null
分档：对每个 n，pool_n = 昨日 consec == n，ok_n = 今日 status=limit_up 且 consec == n+1
      pool_n < 3 → rate=null，前端显示「样本不足」
```

溢价：

```
universe = 昨日 consec>=1 且今日有成交 且 change_pct 非空
close_median = median(change_pct)
close_avg    = mean(change_pct)
win_rate     = count(change_pct > 0) / n * 100
open_avg     = mean((open / prev_close - 1) * 100)     # 前复权同口径
open_win     = count(open > prev_close) / n * 100
n < 5 → premium = null
```

分位：

```
hist = market_metrics[key] 中 date < as_of 的最近 1250 个有效值
pct  = round(100 * count(x <= value) / len(hist))
p10/p50/p90 = 最近 1250 样本的 nearest-rank 分位（复用 market_metrics._quantile）
history.as_of = market_metrics 最后一行日期；若 < as_of 且 as_of 是最新交易日 → stale=true，前端标注「分位截至 MM-DD」
晋级率分位用 regime_history.promo_rate，同窗口、同算法
```

信号文案复用 `market_metrics._signal`：≤10 冰点、≤20 偏冷、≥80 偏热、≥90 过热。

### 3.2 卡片指标与排序

卡片新增一行 10px 灰字（单行，`tabular-nums`，放名称行下方、标签上方）：

```
华映科技  一字  3板
流通 110亿 · 成交 18.6亿 · 换手 17.9%
[福建自贸区] [国企改革] [华为] …
```

| 字段 | 公式 | 单位 | 空值处理 |
|---|---|---|---|
| `float_mv_yi` | `raw_close × float_shares / 1e8` | 亿元，2 位 | `float_shares<=0` 时用 `total_shares`，`mv_basis="total"`，前缀 `≈` |
| `amount_yi` | `amount / 1e8` | 亿元，2 位 | null 时不显示该项 |
| `turnover_rate` | 存储列 | %，2 位 | null 时不显示该项 |

排序（作用于每个梯队内部，监控置顶与状态顺序不变）：

| 模式 | 规则 | 说明 |
|---|---|---|
| `auto`（默认，展示为「首封时间」） | 首封时间升序（越早越前）；同一分钟按封单占流通降序 → 封单额降序 → 小市值 | 首次进入用 auto，用户选择后持久化 |
| `seal` | 封单占流通降序（fuyao `seal_money` / 流通市值），次级键封单额降序 | 无封单数据的行置底；五档缺失不影响该项 |
| `float_mv` | 流通市值升序 | 打板偏好小盘 |
| `amount` | 成交额降序 | 流动性 |
| `turnover` | 换手率降序 | 分歧/换手 |

持久化键：`limit-ladder-sort`（`kv<'auto'|'seal'|'float_mv'|'amount'|'turnover'>`）。

### 3.3 概念龙头标记

纯前端派生（不新增接口），数据来自 `extFields.concept` 解析出的标签数组。

规则：

1. 只统计 `status=limit_up` 且**非 ST** 的股票；ST 板块内部另行判定。
2. 概念黑名单（泛标签，不算题材）：`融资融券、深股通、沪股通、港股通、转融券标的、MSCI、富时罗素、标普道琼斯、机构重仓、基金重仓、QFII重仓、社保重仓、券商重仓、预盈预增、预亏预减、昨日涨停、昨日连板、昨日触涨停、昨日曾涨停`。
3. 有效概念：当日涨停家数 ≥ 3；按涨停家数取前 6 个（避免 96 个概念每个都出龙头）。
4. 龙头：概念内 `boards` 最高；平局依次比 `sealed_vol`（就绪时）、`amount_yi` 降序、`float_mv_yi` 升序。
5. 一只股票可在多个有效概念中夺冠：卡片只显示一个 `龙头` 徽标，tooltip 列前 2 个概念及涨停家数，例如「华为 · 涨停 14 只 · 最高 3 板」。
6. 概念字段未配置或为空：不显示徽标，不报错；「配置」弹窗内加一句「配置概念扩展字段后可显示概念龙头」。

12-04 验收锚点（`ext_gn_ths.所属概念`，非 ST）：

| 概念 | 涨停数 | 龙头 | 依据 |
|---|---|---|---|
| 华为 | 14 | 华映科技 000536 | 唯一 3 板 |
| 人工智能 | 17 | 格尔软件 603232 | 唯一 3 板 |
| 国企改革 | 15 | 华映科技 000536 | 3 板并列，成交额 18.6 亿 > 大唐电信 7.2 亿 |

---

## 4. 接口契约

`GET /api/screener/limit-ladder` 只做**新增**，不改现有字段与含义，旧前端不受影响。

### 4.1 行新增字段

```jsonc
{
  "symbol": "000536.SZ",
  "name": "华映科技",
  "close": 3.97,
  "change_pct": 10.0,
  "boards": 3,
  "status": "limit_up",
  "float_shares": 2760000000,
  "float_mv_yi": 109.70,
  "mv_basis": "float",        // float | total | null
  "amount_yi": 18.59,
  "turnover_rate": 17.86
}
```

### 4.2 `sentiment` 块

```jsonc
{
  "as_of": "2026-12-04",
  "mode": "closed",                      // closed: as_of 为历史日，或 15:05 后且 as_of=最新交易日；否则 intraday
  "live": {
    "limit_up": 39,
    "broken": 28,
    "failed": 72,
    "seal_rate": 58.2,
    "height": 3,
    "height_st": 6,
    "promo": {
      "pool": 91, "ok": 10, "rate": 11.0, "min_pool": 10,
      "by_tier": [
        {"from": 1, "to": 2, "pool": 77, "ok": 7, "rate": 9.1},
        {"from": 2, "to": 3, "pool": 12, "ok": 3, "rate": 25.0},
        {"from": 3, "to": 4, "pool": 1,  "ok": 0, "rate": null},
        {"from": 6, "to": 7, "pool": 1,  "ok": 0, "rate": null}
      ]
    },
    "premium": {
      "pool": 91,
      "close_median": -5.63, "close_avg": -3.04,
      "win_rate": 28.6,
      "open_avg": 1.73, "open_win_rate": 53.8
    }
  },
  "history": {
    "source": "market_metrics",
    "as_of": "2026-12-04",
    "stale": false,
    "limit_up":        {"value": 39,   "pct": 26, "p10": 29.0, "p50": 54.0, "p90": 97.0},
    "seal_rate":       {"value": 58.2, "pct": 13, "p10": 56.3, "p50": 70.1, "p90": 79.6},
    "max_consecutive": {"value": 3,    "pct": 14, "p10": 3.0,  "p50": 5.0,  "p90": 10.0},
    "promo":           {"value": 11.0, "pct": 9,  "p10": 11.3, "p50": 20.0, "p90": 33.3}
  },
  "phase": {
    "key": "ignite", "label": "启动", "days": 2,
    "promo_rate": 0.1124, "seal_rate": 0.5455,
    "first_board": 26, "ge2_count": 10,
    "as_of": "2026-12-04", "smoothed": true
  },
  "notes": [
    "live 为全市场梯队口径（含 ST/北交），与顶部涨停/炸板数一致",
    "分位基于 market_metrics 收盘序列（近 1250 交易日）",
    "封单能力缺失，封单相关字段为 null"
  ]
}
```

类型规则：

- `history.*.value` 是**当日 live 值**（用于在历史分布中定位），`p10/p50/p90` 才是历史样本；`history.as_of` 表示分位序列截止日。两者口径不同，故 UI 只显示「近 5 年分位」，不显示历史原值。
- `seal_rate`、`promo.rate`、`premium.*`、`pct` 均可能为 `null`；前端不得把 `null` 渲染成 0。
- `history` 在 market_metrics 无任何可用行时为 `null`；`phase` 在 regime 无数据时为 `null`。
- `premium` 在样本 < 5 时为 `null`。
- 数值统一 1 位小数（分位为整数），成交额/市值为 2 位。

### 4.3 兼容与性能

- 响应体积增量 < 30 KB（139 行 × 5 字段 + 1 个 sentiment）。
- 不新增请求：情绪块与梯队共用同一份 DataFrame，避免前端二次加载（当前接口 P50 约 1.1s，再加一个请求会明显变慢）。
- market_metrics / regime 读取按 `(path, mtime, size)` 做进程内缓存，单次增量 < 30ms。
- 历史日期分支沿用现有 `_load_enriched_for_date` 慢路径，不额外增加重算。

---

## 5. 前端改动

| 文件 | 改动 |
|---|---|
| `pages/LimitUpLadder.tsx` | 新增 `SentimentStrip`（约 120 行）、`SortMenu`；`StockCard` 增加指标行与龙头徽标；`sortLadderStocks` 增加 `sortMode` 与 `amount/float_mv` 比较；`useMemo` 计算 `leaderMap` |
| `lib/api.ts` | `LimitLadderStock` 增 5 字段；新增 `LimitLadderSentiment` 类型并挂到 `LimitLadderResult.sentiment?` |
| `lib/storage.ts` | 新增 `limitLadderSort: kv<'auto'|'seal'|'float_mv'|'amount'|'turnover'>('limit-ladder-sort')` |

尺寸与样式：

- 情绪条：高 44px，`bg-surface/40`，`border-b border-border`；标签 11px `text-muted`，主值 16px `tabular-nums`，分位角标 10px（`text-bull`/`text-bear` 按冷热）。
- 卡片指标行：10px、`text-muted`、`tabular-nums`、单行截断；不改变卡片圆角与状态底色。
- 龙头徽标：10px，琥珀色（`border-amber-400/30 bg-amber-400/10 text-amber-300`），放在名称前；`title` 里给概念与涨停数。
- 排序菜单：日期行右侧；封单项不依赖五档，fuyao 无数据时该行排末尾并在菜单说明中标注。
- 响应式：< 900px 情绪条换两行，溢价格独占一行。

刷新：沿用现有 `queryKey` 与 SSE `depth_updated` 失效机制，情绪条随梯队一起刷新，不新增定时器。

---

## 6. 验收标准

### 6.1 接口口径断言（任一失败即不通过）

1. `sentiment.live.limit_up === counts.up`
2. `live.limit_up + live.broken + live.failed === tiers 内全部卡片数`（139）
3. `live.seal_rate === round(limit_up/(limit_up+broken)*100, 1)`
4. `live.height === max(boards where status=limit_up 且 name 不含 ST)`
5. `live.promo.pool === sum(by_tier.pool)`；`live.promo.ok === sum(by_tier.ok)`
6. `premium.pool === 昨日涨停池中今日有成交的只数`
7. 所有 `rate/percent` 在样本不足时为 `null`，不是 0
8. 历史日 `as_of=2026-12-03` 时，`history.as_of` 与 `phase.as_of` 均为 12-03

### 6.2 数值基线（2026-12-04 收盘定版）

| 项 | 期望 |
|---|---|
| counts | up 39 / down 67 |
| 状态分布 | limit_up 39 / broken 28 / failed 72 |
| seal_rate | 58.2 |
| height / height_st | 3 / 6 |
| promo | pool 91 / ok 10 / rate 11.0 |
| by_tier | 1→2: 77/7/9.1；2→3: 12/3/25.0；3→4 与 6→7: rate null |
| premium | pool 91；中位 -5.63；均值 -3.04；胜率 28.6；开盘 +1.73；开盘胜率 53.8 |
| 分位 | 涨停 26；封板率 13；高度 14；晋级率 9 |
| p10/p50/p90 | 涨停 29/54/97；封板率 56.3/70.1/79.6；高度 3/5/10；晋级 11.3/20.0/33.3 |
| phase | ignite / 启动 / 2 天 |

> 数据在盘后重同步后 counts 可能变化（实测 12-04 曾从 36 → 39）。验收以「当日定版后重跑一次」的结果为准，先对口径断言，再对数值。

### 6.3 UI 逐项（浏览器 1280×800）

- [ ] 情绪条 7 格齐全，数字与接口一致；「全市场」标签可见
- [ ] 涨停格角标 `p26`，封板率 `p13`，高度 `p14`，晋级 `p9`
- [ ] 高度格小字显示「ST 6板」；晋级格副行显示 `1→2 9.1% · 2→3 25.0%`
- [ ] 溢价格显示中位 `-5.6%` 与胜率，hover 可见均值与样本数
- [ ] 炸板 28 / 断板 72 可见；点击可开启对应筛选
- [ ] 3 板卡片显示：华映科技 `流通 110亿 · 成交 18.6亿 · 换手 17.9%`；格尔软件 `44.8亿 · 1.36亿 · 3.03%`
- [ ] 排序切「流通市值」后 3 板顺序为 格尔软件(44.8) → 大唐电信(104.3) → 华映科技(109.7)
- [ ] 排序切「成交额」后 3 板顺序为 华映科技(18.6) → 大唐电信(7.2) → 格尔软件(1.36)
- [ ] 排序选择刷新页面后保留
- [x] 「封单占流通」排序不依赖 `sealed_ready`（fuyao 补数），空值行置底
- [ ] 龙头徽标：华为→华映科技、人工智能→格尔软件、国企改革→华映科技（成交额压过大唐电信）
- [ ] 未配置概念字段时无徽标、无报错；配置弹窗有提示
- [ ] 切到「跌停」方向时情绪条隐藏，原页面行为不变

### 6.4 降级场景

| 场景 | 期望 |
|---|---|
| `sealed_ready=false` | fuyao 封单仍展示；fuyao 也失败时行字段 null、不显示 0，auto 回退小市值 |
| 概念字段未配置 | 无龙头徽标、无概念分布；配置入口可到达 |
| market_metrics 未更新到 as_of | `history.stale=true`，界面显示「分位截至 12-03」 |
| 历史日期 | 情绪、分位、阶段都按该日计算；无未来数据 |
| 停牌股 | 不计入晋级 pool 与溢价样本 |
| ST 股 | 高度分列；龙头判定排除；ST 板块内单独判定 |
| 某档 pool < 3 | 该档 rate=null，展示「样本不足」 |

### 6.5 回归

- 涨停/炸板/断板筛选、概念/行业分布、板块 tab、K 线弹窗、封单监控入口行为不变
- `direction=down` 的连跌梯队数值与现在一致
- `ext_columns` 为空、单字段、双字段三种情况均不报错
- 现有 `limit-ladder` 消费方（AI 助手工具、监控规则）不受新增字段影响

### 6.6 性能

| 场景 | 预算 |
|---|---|
| 最新日 + 缓存命中 | P50 ≤ 1.2s（现状 0.9–1.1s，允许 +100ms） |
| 情绪块新增耗时 | ≤ 50ms |
| 前端首屏卡片数 | 不低于当前（指标行不得挤掉一屏卡片数超过 1 行） |

### 6.7 单测（后端纯函数）

新增 `backend/tests/test_limit_ladder_sentiment.py`，用构造 DataFrame 覆盖：

1. `test_seal_rate_zero_denominator` → null
2. `test_promo_pool_min`（9 只 → null，10 只 → 计算）
3. `test_promo_by_tier_small_sample`（pool=1 → rate null）
4. `test_premium_median_resists_outlier`（含 +20% 样本时中位不变、均值偏移）
5. `test_height_excludes_st`（ST 6 板、非 ST 3 板 → height=3, height_st=6）
6. `test_suspended_excluded_from_pool`（昨日涨停今日无成交 → 不计入 pool）
7. `test_percentile_matches_market_metrics`（与 `_pctile` 结果一致）

---

## 7. 实施顺序

| 步 | 内容 | 文件 | 预估 |
|---|---|---|---|
| 1 | 后端行字段 + `sentiment` + 分位缓存 | `api/screener.py` | 0.5d |
| 2 | 单测 + 数值基线校验 | `tests/test_limit_ladder_sentiment.py` | 0.5d |
| 3 | 情绪条 + 类型 | `LimitUpLadder.tsx`、`api.ts` | 0.5d |
| 4 | 卡片指标 + 排序 + 存储键 | 同上、`storage.ts` | 0.5d |
| 5 | 龙头派生 + 配置提示 | `LimitUpLadder.tsx` | 0.5d |
| 6 | 构建、浏览器验收、文档、提交 | — | 0.5d |

约定：只提交本次改动文件，排除工作区里用户自己的 `docs/lianban-archive-learning-plan.md`；代码与本文档同批 commit。

---

## 8. 风险与待决

1. **口径表述**：情绪条 39、总览条 37、分位历史 36 会同时存在。已用「全市场」「受筛选影响」「近 5 年分位」三个标签区分；若评审认为仍易误解，备选方案是情绪条也跟随板块筛选（不推荐，打板需要全市场视角）。
2. **概念质量**：单只股票最多 38 个概念标签，96 个概念满足「≥3 涨停」。黑名单 + 前 6 是经验规则，后续可改为「概念热度分」或人工主线库；本期先保证可解释。
3. **阶段标签滞后**：12-04 原始晋级率 11%（p9）、封板率 58%，但 `phase` 仍为「启动」（EMA + 连续确认）。情绪条同时展示原始分位，避免只给一个滞后结论。
4. **停牌复牌股的连板计数**：600180 停牌期间连板数保留，复牌直接显示 6 板；已按「非 ST 高度」与「ST 单列」处理，后续可在卡片加「停牌复牌」标记。
5. **深度能力恢复后的升级**：封单就绪后，排序新增「封成比（封单额/成交额）」，龙头平局优先封单额；本期先留接口位（`sealed_vol` 已存在）。
6. **均值口径**：溢价同时给均值与中位，默认展示中位；需要向用户解释「均值被尾部拉平」。
7. **合规**：本期不新增市场指标，只展示已有序列与梯队统计量，不触发「新指标需与上证指数回测顶底识别力」的约束；也不构成投资建议。

---

## 附录 A：12-04 核对数据

状态分布：`limit_up 39 / broken 28 / failed 72`（合计 139）。

涨停分档（含 ST）：首板 28、2 板 7、3 板 3、6 板 1（*ST瑞茂）。

晋级（昨日 12-03 涨停 91 只）：今日晋级 10 只；1→2 7/77、2→3 3/12、3→4 0/1、6→7 0/1。

昨日涨停今日表现（n=91）：中位 -5.63%、均值 -3.04%、胜率 28.6%、最好 +20.0%、最差 -15.6%、开盘均值 +1.73%、开盘胜率 53.8%。

卡片样本（`raw_close × float_shares`）：

| 代码 | 名称 | 板 | 流通市值 | 成交额 | 换手率 |
|---|---|---|---|---|---|
| 000536.SZ | 华映科技 | 3 | 109.70 亿 | 18.59 亿 | 17.86% |
| 603232.SH | 格尔软件 | 3 | 44.80 亿 | 1.36 亿 | 3.03% |
| 600198.SH | 大唐电信 | 3 | 104.29 亿 | 7.17 亿 | 6.88% |
| 002268.SZ | 电科网安 | 2 | 142.91 亿 | 2.70 亿 | 1.89% |
| 001255.SZ | 博菲电气 | 2 | 19.70 亿 | 0.76 亿 | 3.92% |

分位窗口：近 1250 个交易日（`market_metrics.ROLL_WINDOW`），promo 同窗口。

---

## 9. Fuyao 增量：把「不在本期」的四项拉回来

> 2026-12-04 用线上已验证的 fuyao API Key 实测，不是纸面字段。
> 结论先行：**封单额、首封时间、开板次数、涨停原因这四项，fuyao 特色数据一次就能补齐，不需要等 `DEPTH5_BATCH`。**

### 9.1 实测结果

| 接口 | 12-04 实测 | 与本地对照 |
|---|---|---|
| `GET /api/a-share/special-data/limit-up-pool` | `total=39`，一次取全（`size≤200`） | 涨停 39，**完全一致** |
| `GET /api/a-share/special-data/limit-break-pool` | `total=27` | 本地 `broken=28`，**差 1 只，待定位** |
| `GET /api/a-share/auction/short-term-benchmark` | 6 只（常山北明 +4.29%、金牛化工 +2.91%…） | 新增，本地无对应 |
| `GET /api/a-share/auction/snapshot` | 单次 ≤50 个 `thscodes`，`stage=live/final` | 本地 `auction_scan` 有竞价，缺未匹配量/量比 |

涨停池字段（实测返回，`item[]`）：`thscode/ticker/name/is_st/is_new/last_price/price_change_ratio_pct/limit_up_time/limit_up_reason/continue_day_text/continue_day_cnt/seal_money/max_seal_money`，另带未文档化的 `open_times`。

炸板池字段：`open_times/turnover_ratio_pct/turnover` 为文档字段；实测另带未文档化的 `first_seal_time/last_seal_time`。

### 9.2 P0（新增第四项）：卡片「封板质量」

原方案里「封单」排序因为 `sealed_ready=false` 只能降级禁用。改用 fuyao 后，行字段直接补：

| 字段 | 来源 | 说明 |
|---|---|---|
| `seal_money_yi` | `seal_money/1e8` | 当前封单额（亿） |
| `seal_ratio_pct` | `seal_money/(float_shares×last_price)` | 封单/流通市值，跨市值可比 |
| `peak_seal_yi` | `max_seal_money/1e8` | 峰值封单额（亿） |
| `first_seal` | `limit_up_time` | 首封时间 `HH:MM` |
| `open_times` | 涨停池/炸板池 | 开板次数，`null` 显示「—」，**不当 0** |
| `limit_reason` | `limit_up_reason` | 涨停原因，单行省略号 + 悬浮全文 |

卡片第二行建议：`封 4.09亿 · 9.1%流 · 09:25首封 · 开— · 抗量子密码…`

排序改造：

- `seal` 排序口径从「封单额」改为 **封单/流通市值降序**（绝对额会偏向大盘股），次级键封单额降序。
- `auto` 默认按首封时间升序；同一分钟再按封/流、封单额、小市值兜底；首封缺失的行置底。
- 封单缺失的行置底，不参与该排序。

12-04 基线（39 只涨停，`float_shares` 本地 join）：

- 封单额中位 **0.53 亿**，≥1 亿 15 只，≥3 亿 2 只；
- 封/流中位 **0.74%**，>2% 仅 **7 只**；
- 首封 09:25 共 7 只，≤09:35 共 12 只；
- `open_times` 为 `null` 12 只，≥3 次 14 只；
- 涨停原因覆盖率 **39/39**。

样本（可直接做验收断言）：

| 代码 | 名称 | 板 | 首封 | 开板 | 封单 | 峰值封单 | 封/流 |
|---|---|---|---|---|---|---|---|
| 603232.SH | 格尔软件 | 3 | 09:25 | — | 4.09 亿 | 51.97 亿 | 9.13% |
| 600198.SH | 大唐电信 | 3 | 09:25 | 3 | 0.58 亿 | 4.36 亿 | 0.56% |
| 000536.SZ | 华映科技 | 3 | 10:15 | 2 | 0.53 亿 | 2.02 亿 | 0.49% |
| 002642.SZ | 荣联科技（炸板） | — | 09:57 | 15 | — | — | 换手 45.7% |

这张表本身就是打板用户的决策面：格尔软件是「竞价一字 + 9% 流通封单」，大唐/华映是「早封但被反复撬开、封单只剩峰值的一到两成」。

### 9.3 P1：炸板池从「一个数字」变成「怎么炸的」

现在炸板 tab 只告诉你「炸了」。fuyao 补三件事：

- `open_times`：反复开板 ≥3 次单独标红（12-04 有 14 只涨停也是 ≥3 次，说明「封住」不等于「封得硬」）；
- `first_seal_time / last_seal_time`：区分「早盘炸」和「尾盘炸」，后者对次日更伤；
- `turnover_ratio_pct / turnover`：炸板换手，配合本地 `turnover_rate` 交叉校验。

**口径纪律**：27 vs 28 的 1 只差异没查清前，情绪条的封板率分母**继续用本地口径**，fuyao 只做卡片补数。否则同一屏出现 58.2% 和 59.1% 两个封板率，比没有更糟。

### 9.4 接入方式（不新建表、不改管道）

1. `FuyaoClient` 增 `limit_up_pool(date_ms, page, size, sort_field)`、`limit_break_pool(...)`，沿用现有信封解包与 `FuyaoError`。
2. 新增 `services/limit_board_enrich.py`：按 `(as_of, pool)` 做 **60s TTL 缓存 + 单飞**，超时 3s，异常返回空 map。
3. `limit_ladder` 响应在行上并入上述字段；空 map 时字段为 `null`，前端整行「封」信息不渲染、该行排序置底，页面仍 200。
4. 每次刷新只多 2 个请求（39 + 27 各一页），不逐票查。
5. 频控 `4001` 无公开 QPS：失败退避 1 次，仍失败则回落到 5 分钟 stale 缓存。

### 9.5 P2（先不做，但路线清楚）

- **次日竞价条**：09:15–09:25 用 `auction/snapshot` 拉「昨日涨停 39 + 炸板 27」（≤50/只，2 次请求），出高开率、竞价额、未匹配量。盘前 10 分钟价值最高，但属于新模块，不与本期混做。
- **人气徽标**：`hot-stock-list` Top30 + `hot-stock-rank-trend`，给龙头加「人气第 N / 升 X 位」。注意是 24h/小时榜，需轮询。
- **30 日天梯热力**：`limit-up-ladder` 每个板位最多 4 只，39 只涨停覆盖不全，只能做高标辅助视图，**不能当晋级率分母**。
- **跌停池对齐**：`limit-down-pool` 可校验 `direction=down` 的 67 只，优先级最低。

### 9.6 验收断言（fuyao 部分）

1. `limit-up-pool` 12-04 `total=39`，39 行全部有 `seal_money` 与 `limit_up_reason`。
2. 封单额中位 0.53 亿、≥1 亿 15 只、封/流中位 0.74%、>2% 7 只。
3. 首封 09:25 共 7 只、≤09:35 共 12 只；`open_times=null` 12 只、≥3 次 14 只。
4. 格尔软件 `seal=4.09亿 / max=51.97亿 / 09:25 / 9.13%`；大唐电信 `open_times=3`；荣联科技 `open_times=15`。
5. 断网/500/超时：行字段 `null`，页面 200，该行排序置底，不出现 NaN/undefined。
6. 缓存命中时二次请求不产生 fuyao 调用（打日志计数验证）。

### 9.7 风险与未确认

- `open_times` 在涨停池是**未文档化字段**，且 12/39 为 `null`。`null` 可能是「未开板」也可能是「上游缺失」，UI 统一显示「—」，不能推断为 0。
- `seal_money` 是「当前封单额」，盘中秒级变化，60s 缓存必然滞后，**不能作为下单依据**，只能做盘面强弱参考。
- `max_seal_money` 是否含集合竞价峰值未确认。实测 37/39 的 `seal/max < 50%`、中位仅 13%，说明「存续率低」是普遍现象而非个股信号；因此本期**只展示两个原值，不做衰减打分**。
- 炸板 27 vs 本地 28 的差异未定位（可能是北交所/新股/ST 口径）。未对齐前不改分母。
- 特色数据接口的 QPS 配额未公开，`4001` 只能靠缓存与退避兜底。

### 9.8 对实施顺序的影响

原六步不变，把「封板质量」插到第 2 步之后：

1. 情绪条（本地数据）
2. 卡片市值/成交/换手
3. **fuyao client + enrich 服务 + 封板质量字段/排序**（新增）
4. 概念龙头
5. 前端整合与降级
6. 验收与提交

---

## 10. 实现记录（2026-12-04）

### 10.1 后端

| 文件 | 改动 |
|---|---|
| `backend/app/plugins/fuyao/client.py` | 新增 `limit_up_pool()` / `limit_break_pool()`，沿用信封解包与 `FuyaoError` |
| `backend/app/services/limit_board_enrich.py` | 新建；60s TTL + 单飞锁 + 3s 超时；涨停池/炸板池合并为 `{symbol: {...}}`；失败返回空 map |
| `backend/app/services/limit_ladder_sentiment.py` | 新建；live 计数/封板率/高度(ST 分列)/晋级率(含分档)/昨日溢价/market_metrics 分位/regime phase |
| `backend/app/services/screener.py` | 新增 `load_prior_day_cols(as_of, cols)`，窄读前一交易日 enriched 列 |
| `backend/app/api/screener.py` | 行字段 `float_mv_yi/mv_basis/amount_yi/turnover_rate/seal_money_yi/seal_ratio_pct/peak_seal_yi/first_seal/last_seal/open_times/limit_reason/fuyao_pool`；响应新增 `sentiment`；修复 `depth_service` 缺失时 `up_map/down_map` 未初始化的潜在 `UnboundLocalError` |

口径修正（已按实测落地，替换本文早期估算）：

1. `enriched.change_pct` 是小数制（0.0997），溢价统计统一 ×100。
2. 晋级率/溢价的「昨日涨停池」剔除北交所（`.BJ`），分母 91 与手工核算一致（12-03 全 A 92 只，含 1 只北交）。
3. `close_avg` 实测 **-3.04%**（早期 -0.03% 系单位错误）；`open_avg 1.73%`、`open_win 53.8%` 为当前实现值。
4. 12-04 直调结果：涨停 39 / 炸板 28 / 断板 72；封板率 58.2%；高度 3（ST 6）；晋级 10/91=11.0%，分档 77/7/9.1、12/3/25.0、1/0/null、1/0/null；溢价中位 -5.63%、胜率 28.6%；phase `ignite` 2 天；分位 limit_up p26 / seal p13 / height p14 / promo p9。

### 10.2 前端

- `lib/api.ts`：补 `LimitLadderStock` 封板质量字段与 `LimitLadderSentiment` 类型；响应挂 `sentiment`。
- `lib/storage.ts`：新增 `limitLadderSort`（auto/seal/float_mv/amount/turnover），持久化排序选择。
- `pages/LimitUpLadder.tsx`：
  - 顶部 `SentimentStrip`：涨停/炸板/断板、封板率、高度（ST 分列）、晋级率、昨日溢价、阶段；分位 hover 显示 p10/p50/p90；仅涨停方向显示。
  - `StockCard`：封板质量行（封单额 / 封单占流通 / 首封 / 开板次数，开板 ≥3 标红）+ 涨停原因 + 市值/成交/换手行；跌停方向只显示市值三项。
  - `SortMenu`：首封时间（默认）/ 封单占流通 / 流通市值 / 成交额 / 换手率；空值一律排末尾，监控置顶不变。
  - 概念龙头：同概念（黑名单剔除、ST 与北交剔除）涨停 ≥3 只取前 6 概念，按 板数 → 封单额 → 成交额 → 小市值 选龙头；卡片左上角「龙」徽标，hover 显示概念与同概念涨停数。
  - 首次使用（无本地 ext 配置）默认带出 `ext_gn_ths.所属概念`（分隔符 `;`，显示前 4 个），否则龙头与概念分布默认不可见；用户主动清空配置后不再回填。
  - 卡片名称完整展示：名称改为可换行、不再 `truncate`；「一字」与板块标记移到代码行，卡片最小宽度 140→150px；实测全部卡片 `scrollWidth ≤ clientWidth`，无省略号。
  - 默认排序改为「首封时间」：`first_seal` 升序为主，同分钟按封单占流通 → 封单额 → 小市值兜底；首封缺失（炸板/断板或 fuyao 缺字段）行置底，其余排序键不变。

### 10.3 验证

1. 接口直调（`DataStore` + stub depth）：字段与 §6.2 基线逐项对齐；热调用 0.07–0.15s。
2. 页面实测（`beta.lazhuzai.com/limit-ladder`，12-04）：情绪条数值与接口一致；卡片显示 `封 4.09亿 / 9.13%流 / 09:25封`、`开3` 标红、涨停原因、`流通44.8亿 成交1.36亿 换3.0%`。
3. 排序实测：默认「首封时间」下 2 板顺序为神州信息/电科网安/江南化工（均 09:25，按封/流 2.18→1.76→1.28）→ 博菲电气 09:31 → 三未信安 09:38；切「流通市值」后首板首张为兴图新科（流通 26.0 亿，全组最小）。
4. 方向切换：跌停方向情绪条隐藏，卡片保留市值/成交/换手，无封板行。
5. 龙头实测：格尔软件命中「人工智能」龙头（同概念 16 只涨停，3 板、封单 4.09 亿为组内最高）。
6. 名称实测：格尔软件、大唐电信、华映科技、博菲电气、神州信息等 39 张卡片名称均完整显示，无「…」截断。

### 10.4 仍未决

- 炸板池 fuyao 27 vs 本地 28 的 1 只差异未定位；情绪条分母继续用本地口径。
- 涨停池 `open_times` 12/39 为 null，语义未确认，统一显示「—」。
- `max_seal_money` 是否含集合竞价峰值未确认，只展示原值不做衰减打分。

## 11. 封板时间轴（12-05）

### 11.1 目标

不打外部接口、不依赖分钟数据，只用涨停池/炸板池已有的 `first_seal / last_seal / open_times / status`，把「几点封、封到几点、有没有炸过」变成卡片上可一眼比较的形状。位置在「市值/成交/换手」行之后、概念标签之前，横向铺满卡片，不挤压名称。

### 11.2 口径

- 时间范围 **09:25–15:00**；集合竞价首封（09:25）落在最左端。
- **午休压缩**：09:25–11:30 映射到 0–51.0%，13:00–15:00 映射到 51.0–100%；51% 处画一条分隔线。这样 11:30 与 13:00 相邻，不会出现中间一段空白。
- **涨停（limit_up）**：首封 → 15:00 画红色实心条，表示封至收盘；`open_times > 0` 时在条上叠加斜纹，表示中途开过板；`open_times` 为 null 时不加斜纹（未知不等于 0）。
- **炸板（broken）**：首封 → `last_seal` 画紫色实心条，`last_seal` → 15:00 画紫色虚线，表示收盘未封；没有 `last_seal` 时只画首封标记。
- **断板（failed）、无首封、跌停方向**：整个组件不渲染，卡片自然回缩。
- hover 显示「首封 / 末封 / 开板次数 / 封至收盘或收盘未封」；`open_times` 为 null 时显示「开板未知」，不写「— 次」。

### 11.3 实现

- `frontend/src/pages/LimitUpLadder.tsx`：新增 `SealTimeline` 组件与 `timelinePct()` 映射函数；常量 `TL_START/TL_LUNCH/TL_PM/TL_END`。
- 轨道高 10px、封板条高 6px，首封位置画 2px 竖线标记；组件 `role="img"`，`aria-label` 即完整口述。
- 无新增接口字段、无新增依赖、无外部请求；历史交易日同样可用。

### 11.4 验证

1. 12-04 页面实测（1111px 视口）：已渲染的 64 张涨停/炸板卡片全部带时间轴；ST 3 只（*ST瑞茂、ST东时、*ST英飞）因默认 ST 筛选未渲染，其中 *ST英飞无首封，开启 ST 后也会隐藏。
2. 形状抽检：格尔软件 09:25 一字 → 全宽实心；华映科技 10:15 → 条从约 12% 开始；荣联科技 09:57→14:56 → 紫条到约 97%，尾段虚线；先锋电子 09:31→09:34 → 极短紫条 + 长虚线。
3. 文案抽检：`open_times` 为 null 的涨停显示「开板未知」，为 0/正整数时显示「开板 N 次」。
4. 布局抽检：名称仍完整显示（`textOverflow: ellipsis` 且溢出的元素数为 0）；时间轴 `width: 100%`，无横向溢出。

### 11.5 已知限制

- `open_times` 只有次数、没有开板时点，斜纹只表达「开过」，不能表达「几点开、开多久」；真正还原需要分钟数据。
- `last_seal` 只有炸板池提供；涨停池统一按 15:00 处理，若未来 fuyao 补该字段可直接替换。
- 时间轴不区分竞价封板与连续竞价封板，09:25 统一视为首封。
