# AI 助手输入框发送按钮错位修复（2026-12-02）

## 1. 现象

AI 助手抽屉底部输入区，发送按钮（纸飞机）被挤到输入框右缘之外，部分被面板/视口裁掉；输入框边框右侧也对不齐。

## 2. 根因

输入行使用 `flex items-end`：

- `textarea` 带 `flex-1`，但默认 `min-width: auto`。长 placeholder（「提问, Enter 发送 / Shift+Enter 换行」）撑高了 textarea 的最小内容宽度；
- 发送按钮没有 `shrink-0`，在空间不足时被压缩/挤出；
- 容器没有裁切，按钮溢出后绘制到输入框边框之外，在窄面板或浏览器缩放时被视口裁掉。

## 3. 修复

`frontend/src/custom/assistant/ui/AssistantDrawer.tsx` 输入行：

- 容器加 `overflow-hidden`，把任何溢出挡在圆角边框内；
- `textarea` 加 `min-w-0`，允许 flex 正常收缩，不再被 placeholder 的最小内容宽度撑开；
- 发送/停止按钮加 `shrink-0`，保持 32×32 固定尺寸；
- 其余间距、`mr-1.5 mb-1.5`、禁用态与停止生成逻辑不变。

## 4. 验证

浏览器实测（viewports 1111×837）：

| 面板宽度 | 输入行宽度 | textarea 宽度 | 按钮右缘 / 行右缘 | 间距 |
|---|---|---|---|---|
| 720px | 687px | 639px | 1088 / 1095 | 7px |
| 480px（最小宽度） | 447px | 399px | 1088 / 1095 | 7px |

两种宽度下按钮都完整落在输入框圆角内，无裁切；发送、停止、Enter 提交逻辑未改动。

## 5. 二次调整：按钮垂直居中（2026-12-02）

用户要求发送按钮改为垂直居中。输入行由 `items-end` 改为 `items-center`，按钮去掉 `mb-1.5`，保留 `mr-1.5`；`shrink-0` 与 `overflow-hidden` 不变。

实测（720px 面板）：

- 输入行高 40px，按钮 32px；
- 上间距 4px、下间距 4px（`centered: true`）；
- 右间距 7px，按钮四边均在输入框内。

多行输入时 textarea 高度增长，`items-center` 会让按钮始终相对整行垂直居中。
