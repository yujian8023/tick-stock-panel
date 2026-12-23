# 退市监控 P1 后端落地记录

> 2026-12-23。对应规划 [`delist-monitor-plan.md`](./delist-monitor-plan.md) 的 P1-A/P1-B/P1-C。状态：后端完成、已部署、已重建快照；前端 P2 已完成，见 [`delist-monitor-p2.md`](./delist-monitor-p2.md)。

## 1. 交付内容

| 文件 | 作用 |
| --- | --- |
| `backend/app/services/delist_monitor.py` | 快照生成、规则分级、查询、详情、历史、退市案例 |
| `backend/app/api/delist.py` | `/api/delist/*` 六个读/写接口 |
| `backend/app/main.py` | 注册 `delist.router` |
| `backend/tests/test_delist_monitor.py` | 代码域、阈值、连续天数、TTM、分级、快照集成测试 |

快照落盘：`data/delist/snapshot.parquet` + `data/delist/meta.json`；原子写入，重建不阻塞读。

## 2. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/delist/summary` | 各等级计数、1 元/市值临界数、数据截止、缺口 |
| GET | `/api/delist/monitor` | 分页列表；`level/board/rule/st/q/sort/order/page/page_size` |
| GET | `/api/delist/detail?symbol=` | 单只规则清单、120 日序列、最近 8 期财务 |
| GET | `/api/delist/history?symbol=&days=` | 价格/市值序列 |
| GET | `/api/delist/cases?year=&board=` | 已退市案例库 |
| POST | `/api/delist/rebuild` | 管理员重建快照 |

读接口复用 `financials._require_financial`，与 `/api/financials/*` 同权限；重建走 `require_admin`。

## 3. 口径修正（相对规划）

1. **财务触发按“连续两年”而不是单年。** 单年“亏损 + 营收不达标”或“净资产为负”只到 `high`（对应 *ST），连续两年才 `triggered`（对应终止上市）。
2. **净资产两年为负但最新季已转正，标 `待核`，不直接触发。** 例如 `000908.SZ 石药景峰`：2024/2025 年报净资产为负，2026Q1 转正；当前降为 `high` 并打“净资产转正待核”，避免把已完成重组的标的误报为已触发。
3. **已退市标的从当前监控剔除。** 以 `universe_delisted.parquet` 的 `delist_date <= as_of` 为准；退市整理期/更早退市不再混入当前列表。`cases` 仍保留全部历史。
4. **停牌不抵消“已连续满 20 日”。** 已满 20 日但当日停牌的标的仍判 `triggered`；未满 20 日的停牌标的按剩余天数进入 `high/watch/observe`。
5. **成交额补进快照。** `_series` 收集 `amount`，列表可直接显示最新成交额。

## 4. 当前实测（2026-12-23 收盘）

- 监控域：**5,588** 只（已剔除退市、B 股、ETF、可转债）。
- 分级：`triggered 4 / high 97 / watch 61 / observe 8 / none 5,418`。
- 已触发 4 只：`688496.SH *ST清越`、`600180.SH *ST瑞茂`、`002717.SZ *ST岭南`、`000656.SZ 金科股份`，均为连续 20 个交易日收盘低于 1 元（部分当日停牌）。
- 面值临界：`000826.SZ *ST启环` 18 日、0.29 元；`600537.SH *ST亿晶` 11 日、0.39 元。
- 反例：`600519.SH 贵州茅台` 为 `none`，六条规则均未触及。

## 5. 验证

```bash
# 语法
python3 -m py_compile backend/app/services/delist_monitor.py \
  backend/app/api/delist.py backend/app/main.py

# 容器内跑测试（镜像未装 pytest，用等价断言 runner）
docker cp backend/tests/test_delist_monitor.py tsp:/tmp/test_delist_monitor.py
docker exec -w /app -e PYTHONPATH=/app tsp /app/.venv/bin/python -c "
import sys; sys.path.insert(0,'/tmp')
import test_delist_monitor as t
from pathlib import Path; from tempfile import mkdtemp
for fn in ['test_board_and_a_share_domain','test_streak_counts_tail_only',
           'test_ttm_from_annual_plus_ytd_minus_last_year',
           'test_classify_price_and_halt',
           'test_classify_financial_two_years_vs_single_year']:
    getattr(t, fn)(); print('PASS', fn)
p=Path(mkdtemp())/'data'
t.test_build_snapshot_filters_delisted_and_marks_triggered(p); print('PASS build_snapshot')
"

# 真实快照重建
docker exec tsp /app/.venv/bin/python -c "
from pathlib import Path
from app.services import delist_monitor as d
print(d.build_snapshot(Path('/app/data')))
"
```

结果：6 组测试全部通过；真实快照重建成功；`app.routes` 已出现 6 条 `/api/delist/*` 路由。

## 6. 已知缺口

- 股东人数未接入，T04 停用。
- 审计意见/内控意见未接入，F04/F05 不判定。
- 扣非净利润未接入，财务组合用利润总额/净利润/归母净利润三者孰低。
- 上市标准未接入，科创板研发型/第五套只能按上市年份标“待核”。
- A+B 公司总市值用 A 股收盘价 × 总股本近似；历史股本变动未还原。
- 盘中刷新、自动告警、公告事件（规范类/重大违法类）留到 P3/P4。
- 容器镜像未安装 pytest，单测以等价断言 runner 执行；CI 若装 pytest 可直接 `pytest backend/tests/test_delist_monitor.py`。

## 7. 下一步（P2）

前端新增 `/delist-monitor`：顶部 4 卡、等级/板块/规则/ST 筛选、表格、右侧详情抽屉、案例 Tab；接入 `lib/api.ts` 与菜单配置。完成后补页面截图验收，再进入 P3 回测调参。
