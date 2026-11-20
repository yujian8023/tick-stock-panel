# 蜡烛仔 AI · 品牌资产

A股量化工作台（原 TSP / Tick Stock Panel）的品牌升级方案。命名、标志、宗旨均在本目录内完成，**不覆盖**仓库原有的 `brand/` 资产。

> 第 1 版（知微 / 紫色阶梯）已作废，`品牌手册.html` 保留作过程存档。
> 现行形象：**蜡烛仔 · 3D 光面版**，见 [`mascot/角色形象.html`](./mascot/角色形象.html)（1 主形象 + 6 表情 + 6 动作 + 1 工作脸，按用户参考图重做）。
> `lazhu2/` 是上一轮扁平拟人版，保留用于 favicon 等小尺寸场景；`lazhu/` 是更早的红白极简版（带绿点/气泡），已否决。

- 现行角色形象（3D 光面，六脸六动作）：[`mascot/角色形象.html`](./mascot/角色形象.html) · 说明：[`mascot/README.md`](./mascot/README.md)
- 扁平拟人版（小尺寸/矢量备用）：[`lazhu2/拟人版.html`](./lazhu2/拟人版.html)
- 标志提案（四版蜡烛仔 + 字标 + 应用）：[`lazhu/标志提案.html`](./lazhu/标志提案.html)
- 品牌手册（第 1 版，仅存档）：[`品牌手册.html`](./品牌手册.html)
- 标志候选（红绿四方向，选型过程）：[`options/方案对比.html`](./options/方案对比.html) · 候选名：[`options/候选名.html`](./options/候选名.html)
- 可直接粘贴的文案： [`文案与宗旨.md`](./文案与宗旨.md)
- 快速预览： [`png/preview-cover.png`](./png/preview-cover.png)（封面） · [`png/preview-apps.png`](./png/preview-apps.png)（站内应用）

## 一句话

> **蜡烛仔 AI** —— 一支会说话的 K 线。
> 红绿都看得懂，涨跌都算得清。
> 把工具交给散户，把判断留给自己。

## 目录

```
brand-2026/
├── mascot/                    # 现行形象（3D 光面版，按参考图重做）
│   ├── 角色形象.html              # 1 主形象 + 6 表情 + 6 动作 + 1 工作脸 + 配对表
│   ├── README.md                  # 素材清单、生成记录、使用规矩
│   ├── png/                       # hero / face-1..7 / pose-1..6
│   └── raw/                       # 原图与用户参考图
├── lazhu2/                    # 上一版（扁平拟人，小尺寸/矢量备用）
│   ├── 拟人版.html                # 三个动作 + 四张脸 + 尺寸 + 应用
│   ├── zai-stand/wave/step.svg    # 站桩仔 / 招手仔 / 跨步仔
│   ├── zai-worry/wow/wink.svg     # 愁 / 惊 / 眨眼
│   ├── zai-stand-16exact.svg      # 16px 缩减版（只留脸）
│   └── png/ · build_zai.py build_page2.py
├── lazhu/                     # 上一版（红白极简，带绿点/气泡），已否决
├── options/                   # 选型过程（红绿四方向 + 七个候选名）
├── 品牌手册.html               # 第 1 版存档，顶部已标注作废
├── 文案与宗旨.md               # 现行文案（蜡烛仔 AI）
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
