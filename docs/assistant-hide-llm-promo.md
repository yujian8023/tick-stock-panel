# 隐藏 AI 助手的大模型推广条（2026-11-20）

## 现象

AI 助手抽屉标题行中间有一条琥珀色跑马灯横幅，滚动展示 RunningHub 中转服务推广文案（"Claude、ChatGPT、Gemini 等国际模型直连…最高优惠 80%…通过此链接注册赠送 1000 RH 积分"），右侧带一个可关闭的 X，但关闭后只是 7 天内不再显示，到期又自动恢复。

## 改动

`frontend/src/custom/assistant/ui/AssistantDrawer.tsx`

- 删除 `<RhPromoBanner />` 在 `DrawerHeader` 中的渲染；
- 删除 `RhPromoBanner` 组件本体（含跑马灯轨道、邀请链接、7 天 snooze 逻辑）；
- 删除配套常量 `RH_PROMO_URL`、`RH_PROMO_DISMISS_KEY`、`RH_PROMO_SNOOZE_MS`；
- 删除仅为该横幅引入的 `Gift` 图标。

`frontend/src/index.css`

- 删除 `@keyframes rh-marquee`（仅该横幅使用）。

保留：

- 标题行的**模型名 chip**（`MiniMax-M3.1-Flash-Preview` 这类）——它显示当前实际生效的模型/供应商，属于运行状态信息，不是推广；
- 设置页 `settings/AI.tsx` 的 RunningHub 供应商预设——那是可配置的服务商选项（含后端 `/models` 代理），属于功能配置而非助手界面的推广，本次未动。

## 实测

- 构建产物入口 `index-BF1aBHHv.js`，主包内已无 `rh-marquee` / `RhPromoBanner` 相关字样（仅设置页分包 `AI-CMfcri0Q.js` 还有 runninghub，属配置项）；
- 打开助手抽屉，头部文本为 `AI 助手 / MiniMax-M3.1-Flash-Preview`，全文检索 `Claude / ChatGPT / Gemini / 优惠 80% / RH 积分` 均无命中；
- 布局检查：模型 chip 右缘 686px、右侧按钮组左缘 1027px（中间 341px 为原横幅占位），按钮组仍在 header 内，无重叠、无溢出，header 高 56px。
