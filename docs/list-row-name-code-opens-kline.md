# 项目约定：列表页「名称 / 代码」点击 → 日K·分时预览

**状态**：生效（项目级前端交互约定）
**首次落地**：2026-12-09，`/convertible-bond/ipo` 打新助手
**相关文档**：`docs/cycle-row-interaction.md`（`/cycle` 页的列级特例）、`CONTRIBUTING.md`（弹窗与列表通用规范）

## 一、约定（一句话）

任何**列表 / 表格页**，行的第一列（或承载标的名的列）里的**股票名称、股票代码**都是「日K·分时预览」入口，点击弹出全站统一的 `StockPreviewDialog`；**行内其他位置**才落到该页自己的详情（抽屉 / 弹窗 / 跳转）。

不允许再出现「点名称开的是生命周期抽屉」这类语义错位：名称和代码是标的身份，点它就应该是看这只票的走势。

## 二、交互矩阵

| 点击位置 | 打开 | 组件 |
| --- | --- | --- |
| 正股 / 股票名称 | 日K·分时预览 | `components/StockPreviewDialog`（懒加载壳 + `StockPreviewDialogContent`） |
| 股票代码（如 `603163`、`603163.SH`） | 同一日K·分时预览 | 同上 |
| 行内其他单元格 / 整行空白处 | 该页自身详情（抽屉、弹窗、跳转） | 页面自定义 |
| 转债代码 / 转债名称（非股票身份） | 无（保持纯文本） | — |

日K弹窗内建的「`n / N` + 左右键切股」范围 = **当前筛选后命中的全部标的**，与 Screener / Cycle 一致。

## 三、实现要点

1. **热区收敛到单元格，不给整行绑 `onClick`**
   - 整行 `onClick` 继续用于打开页面自己的详情；名称/代码用独立 `<button>`，并在其 `onClick` 里 `e.stopPropagation()`，避免同时触发整行行为。
   - 用 `<button>` 而不是给 `<span>` 加 `onClick`：可键盘聚焦、有 hover 反馈、有 `title` 提示。

2. **symbol 必须是带交易所后缀形态**
   - `StockPreviewDialog` 与 `listNav` 都按 `600000.SH` 这种形态匹配行情；接口常给裸 6 位代码。
   - 统一用 `frontend/src/lib/symbols.ts` 的 `withExchange(code)`（规则与后端 `convertible_bond_lifecycle._symbol` 一致：`60/68/90/11/51/58→SH`、`00/30/20/12/15→SZ`、`8/4/92→BJ`、其余兜底 `SH`）。不要在各页各写一份映射。

3. **navList 用 `toNavItems(rows)`，不要 `uniqueBy` 去重**
   - `toNavItems` 只做 `{symbol, name}` 映射，让 `n / N` 与表格实际行数一一对应；去重会让序号与用户看到的行错位。

4. **关闭即卸载**
   - 由 `StockPreviewDialog` 壳负责：`symbol=null` 时 300ms 后卸载 echarts，页面不要常驻图表实例。

5. **可发现性**
   - 表格上方留一行小字：「点**正股名 / 正股代码** → 日K·分时预览；点行内其他位置 → ×××」。热区文字加 `hover:text-accent hover:underline` + `title`。

参考实现（`frontend/src/pages/ConvertibleBondIpo.tsx`，可直接照抄结构）：

```tsx
const [previewSymbol, setPreviewSymbol] = useState<string | null>(null)
const [previewName, setPreviewName] = useState('')

const openPreview = (r: CbIpoRow) => {
  setPreviewName(r.stock_nm || r.display_name)
  setPreviewSymbol(withExchange(r.stock_id))
}

const previewNavList = useMemo(
  () => toNavItems(rows.map(r => ({ symbol: withExchange(r.stock_id), name: r.stock_nm || r.display_name }))),
  [rows],
)

// 第一列
<button
  onClick={e => { e.stopPropagation(); openPreview(r) }}
  className="font-medium text-foreground underline-offset-2 hover:text-accent hover:underline"
  title="打开日K / 分时预览"
>{r.stock_nm || r.display_name}</button>

// 主组件 return 末尾（与 <DetailDrawer> 同级，不要塞进子组件的 return）
<StockPreviewDialog
  symbol={previewSymbol}
  name={previewName}
  onClose={() => setPreviewSymbol(null)}
  navList={previewNavList}
  onNavigate={(sym, n) => { setPreviewSymbol(sym); setPreviewName(n ?? '') }}
/>
```

## 四、已复用同日K弹窗的页面（2026-12-09 `grep` 结果）

`Dashboard`、`Screener`、`Lots`、`AbnormalMoves`、`LimitUpLadder`、`Watchlist`、`StockAnalysis`、`Cycle`、`Review`、`ConceptAnalysis`、`IndustryAnalysis`、`Monitor`（两处）、`ConvertibleBondIpo`。

这些页面统一走同一个组件，只是热区所在列不同；新增页面按本约定接入，不新建第二套日K弹窗。

## 五、落地验证（打新助手，2026-12-09）

页面 `https://beta.lazhuzai.com/convertible-bond/ipo`，管理员账号，构建 `✓ built in 13.39s`，`tsc --noEmit` 无错误，产物已 `docker cp dist/. tsp:/app/static/`。

| 操作 | 期望 | 实测 |
| --- | --- | --- |
| 点第一列正股名「圣晖集成」 | 打开日K弹窗，生命周期抽屉不出现 | ✓ 弹窗标题 `603163.SH 圣晖集成`、`1 / 74`、日K/分时 tab、日K蜡烛+成交量+分时小图正常；`lifecycleDrawer=false` |
| 点第一列正股代码「603163」 | 同上 | ✓ 弹窗打开（`关闭个股详情` 按钮存在），抽屉未开 |
| 点该行其他单元格（第 7 列评分） | 只开生命周期抽屉，日K不出现 | ✓ 右侧抽屉渲染「发行公告·申购 / 生命周期」，`kbDialog=false` |
| 关闭弹窗 | 遮罩/X 均可关闭，echarts 卸载 | ✓ |

## 六、反例（不要这样做）

- 给整个 `<tr>` 加 `onClick` 直接开日K —— 页面自己的详情入口会被顶掉，且表格大面积点击会误触。
- 名称用 `<span onClick>` 且不 `stopPropagation` —— 会同时弹出日K和抽屉。
- 各页自己写一份「6 位代码补后缀」映射 —— 已统一到 `lib/symbols.ts`，新增交易所/新代码段只改一处。
- 把 `<StockPreviewDialog>` 插在某个子组件的 `return` 里 —— 本轮就踩过一次：误插到 `ParcelCalculator` 尾部，`tsc` 直接报 `previewSymbol` 等未定义。弹窗必须挂在**主组件** return 末尾。

## 七、与 `/cycle` 页的关系

`/cycle` 已有同主题文档 `docs/cycle-row-interaction.md`，记录的是「名称/代码 → 日K、收盘/阶段 → 120日阶段演进」的列级特例，并记录了页面中部有一个不可见 canvas 会拦截点击（`BU_TARGET_OBSCURED`）。本约定是它的上位规则：**名称/代码的语义在全站一致**，其余列按各页自己的语义决定打开什么。
