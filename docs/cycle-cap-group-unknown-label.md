# 周期定位 · 市值分组「未知」显示为「待补元数据」

> 需求：「只做第 1 项」——把周期定位市值分布里的「未知」在 UI 上改名为「待补元数据」。
> 时间：2026-11-23　页面：`/cycle`

## 背景

`attach_meta()` 的市值分组逻辑：

```
cap_yi = close × float_shares / 1e8
cap_group = ≥300亿 大盘 / 50-300亿 中盘 / >0 小盘 / 其余「未知」
```

`float_shares` 来自 `data/instruments/instruments.parquet`（`sync_instruments` 盘前 9:10 与盘后全量同步）。新股上市首日若维表尚未收录，`float_shares=null → cap_yi=null → cap_group="未知"`，用户看到「未知 1」不知何意。

本次实例：920067.BJ 华晟智能，2026-11-23 北交所上市首日，维表 as_of=2026-11-23 但无该条记录（name/float_shares 均缺失），只有 1 根日线，阶段也为「数据不足」。

## 改动（仅前端展示层）

`frontend/src/pages/Cycle.tsx`

- 新增 `capGroupLabel(name)`：`"未知" → "待补元数据"`，其余原样。
- 「市值分布」统计卡渲染处改用该函数。

**未改动**：后端 `cap_group` 取值、「未知」计数口径、`/scan` 返回的 `cap_group`、市值筛选按钮（仍为 全部/大盘/中盘/小盘；「待补元数据」只能在全量下看到，不单独提供筛选）。

## 验证

- 构建 `npm run build` 通过，`docker cp frontend/dist/. tsp:/app/static/` 部署（无需重启）。
- 浏览器 `localhost:3018/cycle`，快照 2026-11-23：
  - 市值分布卡显示「中盘 1954 / 大盘 459 / 小盘 3156 / **待补元数据 1**」；
  - 页面全文检索「未知」字样 = 0 处。
- 该票仍按原口径：不进大盘/中盘/小盘，不进六阶段堆叠（`stage=null`，计入「数据不足」161）。

## 后续（未做）

- 明日盘前 9:10 `sync_instruments` 若收录该新股，`cap_group` 自动变「小盘」，「待补元数据」归 0，无需改代码。
- 若源端长期缺失新股元数据，再评估在维表同步里补录（用行情源的 name/流通股本兜底），届时需单独排期与回测影响面。
