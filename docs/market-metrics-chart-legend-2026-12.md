# 市场指标详情图：辅助线可按图例隐藏（2026-12-07）

## 需求

市场指标详情图的图例此前统一设为 `selectedMode: false`，所有曲线只能看、不能点。
用户要求：**主指标不能通过图例隐藏，辅助指标可以点击图例隐藏。**

## 实现

改动文件：`frontend/src/pages/MarketIndicators.tsx`（`SeriesChart`）。

1. `legend.selectedMode` 由 `false` 改为 `'multiple'`，图例恢复点击切换。
2. 监听 `legendselectchanged`：若被点掉的是主指标（`mainName`，缺省「指标值」），立即
   `dispatchAction({ type: 'legendSelect', name: mainLabel })` 重新选中。
   - 主指标携带 P10 / P90 参考线与面积，隐藏后容易误读，因此强制保留。
   - 辅助线（同轴对照 `compare`、右轴参照 `overlays`）不拦截，可自由隐藏。
3. 监听器随 `option` / `mainName` 重建，并在清理时 `off`，避免重复绑定。

## 验证

本地 `npm run build` → 拷贝 `dist` 到容器 `/app/static` → `docker restart tsp`，刷新
`https://beta.lazhuzai.com/market-indicators`。

以「距MA250偏离」详情为例（主曲线 + MA60偏离 + 上证综指）：

- 点击图例「MA60偏离」：绿色辅助线消失，蓝、橙保留；
- 点击图例「距MA250偏离」：主曲线仍在，不会被隐藏；
- 再次点击「MA60偏离」可恢复。
- 关闭抽屉后卡片墙与其它指标不受影响。

## 回滚

还原 `SeriesChart` 中 `legend.selectedMode` 为 `false` 并删除 `legendselectchanged`
监听即可，无后端与数据变更。
