# 标志方案 · 第 2 版（红绿）

第 1 版是紫色阶梯（见 `../assets/logo-symbol*.svg`），抽象、成立，但用户反馈「看不懂是干什么的」。
这一版回到 A 股自己的语言：红与绿，出四个方向供选择。

## 四个方向

| 编号 | 名称 | 一句话 | 文件 |
|---|---|---|---|
| A | 三连板 | 绿柱起、红柱三连升——它就是行情 | `a-bars.svg` |
| A-2 | 封板 | 红柱顶到涨停线，两绿柱在侧 | `a2-limit.svg` |
| B | 蜡烛仔 | 两根 K 线，前面那根有张脸 | `b-candle.svg` |
| C | 知微印 | 红章一方，白文一个「知」 | `c-seal.svg` |

A-2 是 A 的分支变体，不建议做正式图标；页面上并列只为看差别。

## 配色

| 用途 | 色值 | 说明 |
|---|---|---|
| 品牌红 | `#D8392E` | 主色，比界面 `--bull #F04438` 沉一档 |
| 品牌绿 | `#0F8A5F` | 辅色，比界面 `--bear #12B76A` 沉一档 |
| 墨 | `#16171B` | 文字与 A-2 的封板线 |
| 暗底红 | `#F0524A` | 深色背景时替换品牌红 |
| 暗底绿 | `#17A06F` | 深色背景时替换品牌绿 |

界面里的红绿是功能色，每天都在跳动；品牌红绿必须沉一档，才不会被读成实时的涨跌暗示。
标志里不出现箭头、目标价、收益曲线——红绿表达「市场」，不表达「买点」。

## 尺寸

几何都在 64×64 网格内。16px 的真实栅格化实测结论：

- A：四根柱可对齐到整数像素，16px 仍清楚。
- A-2：封板横线在小尺寸会糊成「帽子」。
- B：表情先糊，两个胶囊的剪影还在；上线前需另出一版无表情的像素版。
- C：16px 会缩成一方红点，做 favicon 反而成立；32px 已能认出是枚红章。

## 重建

```bash
python3 build_options.py            # 四个 SVG + 512/128/32/16 位图
python3 build_options.py b-candle   # 只重建某一个
python3 build_options_page.py       # options/方案对比.html + preview/方案总览.png
python3 build_sheet.py              # options/四方案对照.html + preview/四方案.png
```

依赖本机 Chrome（headless 截图）与 macOS `sips`（缩放）。
注意：Chrome headless 截 16px 这类极小窗口会卡死，统一按大图渲染后再 `sips -z` 派生。

## 文件

```
options/
├── a-bars.svg  a2-limit.svg  b-candle.svg  c-seal.svg
├── png/            # 每个方案 × 512 / 128 / 32 / 16
├── preview/        # 页面与对照图的截图
├── build_options.py  build_options_page.py  build_sheet.py
├── 方案对比.html    # 主交付：四方案 + 深浅底 + 实尺 + 对比表 + 建议
└── 四方案对照.html  # 一张图看四个方向，适合转发
```

尚未落地到站点。选定后需要同步：`frontend/public/favicon.svg`、`src/components/Logo.tsx`、
`Layout.tsx` 侧栏品牌块、`Auth.tsx` / `Onboarding.tsx` 的品牌字，以及 `packaging/` 的 icon.ico / icns。
