# 知微 TICKWISE · 品牌资产

A股量化工作台（原 TSP / Tick Stock Panel）的品牌升级方案。命名、标志、宗旨均在本目录内完成，**不覆盖**仓库原有的 `brand/` 资产。

- 品牌手册（含诊断、命名、构造、宗旨、应用与落地清单）：[`品牌手册.html`](./品牌手册.html)
- 可直接粘贴的文案： [`文案与宗旨.md`](./文案与宗旨.md)
- 快速预览： [`png/preview-cover.png`](./png/preview-cover.png)（封面） · [`png/preview-apps.png`](./png/preview-apps.png)（站内应用）

## 一句话

> **知微 · TICKWISE** —— 见微，知势。
> 把工具交给散户，把判断留给自己。

## 目录

```
brand-2026/
├── 品牌手册.html               # 完整方案，浏览器直接打开
├── 文案与宗旨.md               # 宗旨 / slogan / 首页文案 / AI 口径
├── assets/                    # 矢量源文件
│   ├── logo-symbol.svg            # 主标（浅底）
│   ├── logo-symbol-dark.svg       # 主标（深底）
│   ├── logo-symbol-mono-white.svg # 单色反白
│   ├── logo-symbol-mono-ink.svg   # 单色墨
│   ├── logo-symbol-flat.svg       # 纯紫扁平（无渐变场景）
│   ├── logo-symbol-no-gold.svg    # 无金色（烫印/单色印刷）
│   ├── favicon.svg                # 32px 用（加粗线幅）
│   ├── favicon-16.svg             # 16px 专用，像素对齐
│   ├── icon-tile-dark.svg         # App 图标（深）
│   ├── icon-tile-light.svg        # App 图标（浅）
│   ├── lockup-horizontal-*.svg    # 横版组合
│   └── alt-*.svg                  # 备选命名（尺规 / 筹算）的图形，仅方案对比用
├── png/                       # 位图导出（透明底，除锁版外）
└── scripts/build_assets.py    # 从几何定义一键重建全部资产
```

## 重新生成

```bash
python3 scripts/build_assets.py
```

只依赖 macOS 自带 Chrome 与 `sips`，无第三方库。几何与配色全部集中在脚本顶部常量里，改一处即可全量重出。

## 使用规则（摘要）

| 项 | 规范 |
| --- | --- |
| 网格 | 64×64，单位 8，安全区 8—56 |
| 线幅 | 5（>32px）/ 7（16—32px）/ 2px 像素版（16px） |
| 方点 | 8×8，锚定 (8,46)；**金色只出现在起点** |
| 净空 | 四周 ≥ 16（1/4 图形宽） |
| 最小尺寸 | 16px，切换 `favicon-16.svg` |
| 颜色 | 墨 `#0B0C10` / 紫 `#8B5CF6` / 金 `#D8B25A`；金色面积 ≤ 5% |
| 禁止 | 旋转、加投影、圆角化、换涨跌色、把金色移到顶部 |

红涨 `#F04438` 与绿跌 `#12B76A` 只属于价格与 K 线，不进入品牌与 UI 状态色 —— 沿用原 `brand/README.md` 的语义色纪律。

## 与旧资产的关系

- `brand/`（方括号 + K 线）保持不动，作为历史版本与回滚方案。
- 新标的延续了“全直角、方块、K 线语汇”，但把语义从“终端/代码”改为“一笔成交 → 一段序列 → 一个判断”。
- 站内替换清单见 `品牌手册.html` 第 08 节，全部是文本与资产替换，不改布局。
- 正式对外前需完成「知微」商标（第 9/36/42 类）与 `tickwise` 域名检索。
