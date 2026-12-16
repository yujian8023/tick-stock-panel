# 具身智能产业链主数据说明与变更记录

配套方案：[`docs/industry-chain-research-plan.md`](../industry-chain-research-plan.md)（v4）。
主数据：[`embodied.json`](./embodied.json)。校验：`python3 scripts/validate_industry_chain.py`。

## 一、当前状态（v0.1.0，2026-12-16）

- 环节 14 个（上游 7 / 中游 3 / 下游 4），供应链边 19 条。
- 标的记录 93 条，去重后 84 个（A 股 67 / 港股 3 / 日股 6 / 欧股 3 / 美股 5 / 未上市 9）。
- 证据：A 股 67 条全部为 `pending`，`solid` 0 条——**这是有意的**：在主营构成脚本跑通前，不把"看起来像"写成"真料"。
- 校验结果：PASS（0 error），2 类 warning 属预期：无 polars 跳过标的表存在性校验、部分环节无 A 股标的。

## 二、口径

| 项 | 口径 |
| --- | --- |
| 环节归属 | 人工定义，一家公司只能有一个主环节（`role != related`）；跨环节用 `role=related` |
| 证据等级 | `solid` 主营占比 ≥10% 且可指认；`pending` 有公告/研报线索待核；`concept` 仅题材关联；`reference` 海外/未上市参考 |
| 行情范围 | 只有 A 股 `has_quote=true`；港股、海外、未上市一律 `false`，不参与任何聚合评分 |
| 代码格式 | A 股 `600519.SH`、港股 `09880.HK`；海外/未上市用 `NAME.MARKET` 可读 ID，不做代码校验 |
| 环节分数 | `moat_score` 为人工草案（0–100），仅用于卡片排序，P0 不对外称"评分" |
| 概念板块 | 只用于漏项召回，**不**作为公司池或归类依据 |

## 三、校验规则（`scripts/validate_industry_chain.py`）

纯标准库实现，不引入新依赖；标的表校验为可选降级。

1. 顶层字段齐全，`node_id` 唯一，边两端节点存在，边不重复。
2. 节点 `tier`/`localization` 枚举合法，`moat_score` 0–100，`order`/`level` 为整数。
3. 公司必填 `symbol/name/node_id/role/evidence/evidence_ref/market`，枚举合法。
4. 代码格式：A 股 6 位 + `.SH/.SZ/.BJ`，港股 5 位 + `.HK`。
5. `has_quote`：A 股必须为 true，非 A/HK 必须为 false。
6. 主环节唯一：同一标的多条非 `related` 记录即报错；同一标的同一环节不得重复。
7. `report_date` 超过 180 天告警；A 股证据来源覆盖率 <80% 告警；环节无 A 股标的告警。
8. 可选：传 `--instruments` 时核对代码是否在标的表；缺 polars 或文件不存在则跳过并告警。

```bash
python3 scripts/validate_industry_chain.py
python3 scripts/validate_industry_chain.py --instruments ../tsp-data/instruments/instruments.parquet
python3 scripts/validate_industry_chain.py --json
```

## 四、待办（按 P0 顺序）

1. **代码存在性校验**：在有 polars 的环境（项目 `uv` 环境）跑一次 `--instruments`，清除退市/写错代码。
2. **主营构成抓取**（S0-1 后半）：东财 F10 `BusinessAnalysis/PageAjax?code=SH600519`（需 gzip），落 `zygcfx` 的 `MAINOP_TYPE=2` 行；按主营占比给 `solid/pending` 升降级，并回填 `evidence_ref` 与 `report_date`。
3. **漏项审计**（S0-2）：概念快照 `ext_gn_em` 差集，输出"可能漏项"清单，人工判定留痕。
4. **加载与聚合服务**、**API**、**页面**：见方案第十节 S1-2 起。

## 五、变更记录

### 2026-12-16 v0.1.0

- 新建主数据：14 环节、19 条供应链边、93 条标的记录（84 个去重标的）。
- 新建 `scripts/validate_industry_chain.py`：8 类规则，纯标准库，标的表校验可降级。
- 口径决定：A 股证据统一 `pending`，待主营脚本核验后再升 `solid`；海外/未上市只作位置参考，无行情。
- 已知差异：方案文档写"80–100 家"，本版为 84 个；缺口集中在需要公告核实的二线公司，不拿题材沾边标的凑数。
