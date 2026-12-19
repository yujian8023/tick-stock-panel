# 全球电力产业链 power v0.1.0（改动记录）

2026-12-19。产业研究模块第三条链，「源 → 网·储 → 荷」三段替代上下游。

## 1. 为什么自建

参考站（ainiusq）只有 AI 相关链，没有独立「全球电力」链，因此按 `docs/four-chains-plan.md` 3.2 节既定设计全量自建，不做迁移。

## 2. 结构

14 环节，三段：

| 段 | 前端 label | 环节 |
| --- | --- | --- |
| up | 源 · 发电侧（flow：电上网） | src/nuclear_op、src/nuclear_equip、src/gas_turbine、src/wind、src/solar |
| mid | 网·储 · 输配与调节（flow：电进园区） | grid/uhv、grid/transformer、grid/automation、sto/bess、sto/pcs、sto/fuel_cell |
| down | 荷 · 用电侧（flow：电进机柜） | load/dc_power、load/ups、load/idc_operator |

边 16 条，全部 `relation=supply`（缺这个字段 validator 会报错）。

## 3. 数据

- 标的 85 条：A 股 61 + 海外参考 24（US 15 / EU 7 / JP 2）
- 真料 48（A 股 79%）、待验 13、概念 0；有财务 61/61
- 真三高 0、准三高 3。电力设备整体毛利率偏低是真实分布，不做人为抬升，也不用三高数字当作环节质量结论
- 「数据日」口径已拆分：页头显示 `主数据日`（chain.updated_at）与 `行情`（board.as_of）两个日期。此前只显示行情日，会与链库页的主数据日看起来矛盾

## 4. 三高适用范围（sangao_scope）

| 值 | 环节 | 卡片表现 |
| --- | --- | --- |
| na | src/nuclear_op、load/idc_operator | 「— 真三高 / 不适用」+ 理由（利润由电价、利用小时、折旧、上架率决定） |
| partial | src/wind、src/solar、sto/fuel_cell | 数字保留 + 「仅参考」 |
| 缺省 full | 其余 9 个环节 | 正常显示 |

环节三高排序表对 `na` 环节显示「不适用」而不是 0。

## 5. 脚本

| 脚本 | 作用 |
| --- | --- |
| `scripts/build_power_chain.py` | 节点/边/A 股/海外/词表单一来源，一次生成 `power.json` 与 `power.keywords.json`。改名单改这里再重跑，不要手改 JSON |
| `scripts/fetch_main_business.py --chain power` | 东财 F10 主营取证，61 家 0 失败 |
| `scripts/judge_chain_evidence.py --chain power` | 通用证据判定：命中专有词 + 占比 ≥15% + 不含 `_ban` ⇒ 真料，否则待验并给 `pending_reason` |

判定注意：输出必须重定向到文件（`> /tmp/x.log 2>&1`）再读，直接管道接 `head` 会因 SIGPIPE 在写盘前中断，表现为「终端显示 48 solid 但文件仍是旧值」。

词表要点：`sto/bess` 只认「储能/电芯/储能电池/电池系统」，不放泛词「电池」，否则动力电池公司会被误升；链级 `_ban` 拦掉纯工程总包、纯设备贸易类披露。

## 6. 前端改动

- 全景链路说明由链级 `tiers` 拼接（`tiers.map(t => t.label).join(' → ')`），不再硬编码「上游/中游/下游」。AI 算力与具身智能的 label 自带「上游 · 」前缀，因此不加「①」序号，避免重复
- 跨层箭头文案取 `tiers[i].flow`（电上网 / 电进园区 / 电进机柜）
- 页头日期口径见第 3 节

## 7. 待办

- `status` 仍为 `draft`，链库页显示「草稿」；是否升 `ready_for_service` 待定
- 待验 13 只（中国核建、特变电工、鹏辉能源、智光电气、潍柴动力、壹石通、三环集团、麦格米特、科华数据、易事特、协鑫能科、豫能控股、宝信软件）等 F10 补占比后复核
- `sto/fuel_cell` 4 家里 3 家因 SOFC 未单独披露而待验，是否保留该环节待判断
- 后续链：生物 / 脑机（`docs/four-chains-plan.md` 3.3 节）
