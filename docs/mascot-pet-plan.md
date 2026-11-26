# 蜡烛仔桌宠落地计划（v2 执行版）

> 状态：P0 / P1 / P2 已落地 · P3 已回退（2026-11-26，保留试用开关）· 决策基线已按 `brand-2026/mascot/方案-站点落地.html` 第 07 节默认锁定
> 版本：2026-11-25 · 依据 `custom/assistant/`、`preferences.json`、`AssistantFloatingButton` 现有实现

## 0. 决策基线（07 默认，已锁定）

| 决策 | 结论 |
|---|---|
| 与 44px 悬浮球的关系 | **替换**：桌宠＝助手入口，`AssistantFloatingButton` 停止渲染（文件保留以便回滚） |
| 手机端 | 不出现形象，**保留 40px 图标态入口**，AI 功能不丢 |
| 登录页 / 引导页 | **两处都留**，各只出现一次 |
| 人格深度 | **轻人格**：userId 哈希出确定性种子 + 固定语料 + 可改名；不接 LLM、不做长期记忆 |

非目标（本轮明确不做）：EmptyState 接管、解说员位、指数涨跌情绪联动、LLM 自由对话、站内位图吉祥物、金币/上升箭头/涨幅图表/锦鲤。

## 1. 架构与目录

沿用 `custom/assistant` 的自包含扩展模式（删目录即卸载），新增独立扩展：

```
frontend/src/custom/mascot/
├── extension.tsx          # 注册 layout.navigation.extra 插槽, order 11
├── MascotPet.tsx          # 常驻宿主: 三态状态机 + 拖拽 + 持久化 + 事件订阅
├── Mascot.tsx             # 纯渲染: props -> inline SVG + 姿态/表情
├── mascot-svg.ts          # 由导出 SVG 转成的 7 表情 / 6 姿态几何片段
├── mascot.module.css      # keyframes + 姿态 transform-origin（唯一动画来源）
├── persona.ts             # seed -> {antenna, finish, tone, lines}
├── lines.ts               # 固定语料表（白名单）
├── useMascotAllowed.ts    # 大屏守卫
├── useMascotProfile.ts    # 读写 preferences.mascot（含乐观更新）
├── ui/MascotBubble.tsx    # 气泡（clamp 到视口内）
├── ui/MascotDock.tsx      # 展开态底部小条（点亮烛火 / 收起）
└── ui/MascotIntroCard.tsx # 登录页 / 引导页一次性触点复用组件
```

耦合边界（只允许这几个方向，不得反向依赖）：

- 读助手状态：`import { useAssistantStore, toggleAssistant, closeAssistant } from '@/custom/assistant/store'`
- 读设计令牌：`@/lib/cn`、Tailwind 的 `bg-surface / border-border / text-foreground` 等
- 写偏好：`@/lib/api` 的 preferences 请求（新增 `mascot` 段）
- 核心改动点仅 3 处：`custom/assistant/AssistantLauncher.tsx`（去掉 FAB 渲染）、`pages/Auth.tsx`（换触点图）、`pages/Onboarding.tsx`（末步加触点）

## 2. 组件 API

```tsx
// Mascot.tsx —— 无状态, 只负责画
type Pose = 'wave' | 'hips' | 'magnifier' | 'cheer' | 'loading' | 'idle'
type Expr = 'wink' | 'squint' | 'laugh' | 'focus' | 'surprise' | 'worry' | 'sleepy'
interface MascotProps {
  pose: Pose
  expr: Expr
  size: number            // 96–180, 低于 96 一律拒绝渲染（回退扁平标记）
  antenna?: 'ball' | 'taper' | 'double'
  finish?: 'glossy' | 'matte'
  animate?: boolean       // 由 prefers-reduced-motion 与调用方共同决定
  onZone?:(zone: Zone) => void   // 展开态才挂热区
}
```

状态机（`MascotPet` 内部，唯一真相）：

```ts
type Mode = 'hidden' | 'compact' | 'expanded' | 'edge'
// hidden   : 未通过大屏守卫 / 用户关闭 / 手机端 → 不挂载
// compact  : 44px 圆标, 只做入口
// expanded : 96–120px, 可拖 / 可点部位 / 可开面板
// edge     : 贴边隐藏, 只露呆毛, 悬停显形
```

## 3. 数据模型

`data/user_data/preferences.json`（每用户独立目录，已存在机制）：

```json
"mascot": {
  "seed": "a91f3c07",
  "name": "蜡烛仔",
  "tone": "steady",
  "visible": true,
  "mode": "compact",
  "pos": { "x": 1380, "y": 620, "edge": "right" },
  "intro_seen": { "auth": true, "onboarding": false }
}
```

接口（沿用现有 preferences 单段 PUT 写法）：

- `GET /api/settings/preferences` → 返回体增加 `mascot`
- `PUT /api/settings/preferences/mascot` → `MascotPrefsIn(BaseModel)` 校验字段白名单后 `preferences.save({"mascot": ...})`
- `seed` 生成：后端 `sha1(user_id)[:8]`，**不落 userId 原文**；未登录/单密码模式下用 `sha1("legacy")`

## 4. 分阶段实施

每个阶段一个 commit，附带 `docs/` 对应小节更新。

### P0 · 资产与骨架（0.5 天）— 已落地

实现方式与计划的差异：没有切片 7 表情 / 6 姿态的静态 SVG，而是把 `mascot_svg.html` 里的**生成器**整体移植成 TS 纯函数（`renderMascotSVG`），姿态与表情按参数组合，避免 42 份重复矢量。

- `custom/mascot/mascot-svg.ts`：生成器移植（26 KB 源码），9 表情 / 6 姿态 / 3 呆毛 / 2 釉面 / `candleLit`；渐变与滤镜 id 带 `uid` 后缀，同页多实例不串色
- `custom/mascot/Mascot.tsx`：`<Mascot pose expr antenna finish size candleLit animate>`，`size` 钳制到 ≥96px
- `custom/mascot/mascot.module.css`：float / antenna-sway / shadow / wave / loading dots / mag-scan，含 `prefers-reduced-motion` 全关
- `custom/mascot/MascotPreview.tsx` + `extension.tsx`：注册 `layout.navigation.extra`（order 11），**仅在 `?mascot=1` 时出现**，带姿态/表情/呆毛/尺寸切换器，不影响线上
- 已移除：金币 + 上升箭头姿态（`coin_arrow`），换成 `idle` 待机（双臂自然下垂）

验收结果：`tsc -b` 通过、`vite build` 通过；6 姿态 × 9 表情 × 3 尺寸实图核对无错位，96px 起可读；dev 3011 各模块经 vite 编译均 200。

### P1 · 渲染内核（1 天）— 已落地

- 动画全部集中在 `mascot.module.css`：float / antenna-sway / shadow / wave(大臂+手腕+弧线) / hips / cheer(双臂交替+原地弹跳) / loading(双臂上下颠+双腿小跑+信号弧+三点) / mag-scan，共 15 组 keyframes
- `transform-origin` 全部按 400×420 用户坐标写死（px 即用户单位），96px 与 180px 共用一套，不依赖布局
- 姿态差异由 wrapper 的 `data-pose` 决定：`cheer` 覆盖为弹跳、`loading` 覆盖为跑动颠，避免与待机浮冲突
- `animate=false` 直接不加 `.animated`；`prefers-reduced-motion` 再兜一层全关
- 尺寸钳制已在 P0 落地（<96px 提升到 96px）

实测修正（很重要）：手臂在躯干**之后**绘制，属于背景层，任何“向身体内侧”的旋转都会让手被躯干吃掉。所以叉腰改成左右臂反向的**向外**摆动（左 `+1°→+4°`、右 `-1°→-4°`），跑动的手改**上下颠**而不是旋转。冻结相位取样核对 6 姿态 × 多相位，无断手、无穿模。

### P2 · 三态 + 拖拽 + 持久化（1.5 天）— 已落地

- `pet-geometry.ts`：形态尺寸、`clampCenter`、贴边判定、贴边定位、缓存解析全部抽成纯函数 + 单测
- `MascotPet.tsx`：`expanded(112×118)` / `compact(44×44)` / `edge(26×32)` 三态；拖拽阈值 8px；拖拽期直接改 DOM style（不重渲染 SVG）；松手才 setState；resize 自动拉回视口
- 贴边：松手时距左右边界 <40px → 2 秒后收成 26×32 窄条（实测只露出呆毛与头顶一丝），`pointerenter` 立刻展开并自动往里推 64px
- 持久化：`localStorage['mascot.pos.v1']` 300ms 防抖落盘，坐标存**中心点**，三态共用同一中心不跳位
- 单测 10 条（`npm run test:mascot`）：钳制、损坏缓存回退、贴边阈值、三态切换、拖拽 260px 后位置与落盘
- 门控：仍由 `?mascot=1` 触发，P3 换掉悬浮球后才常驻

与计划的偏差：**跨设备同步推迟到 P3/P4**。`preferences` 里还没有 `mascot` 段，先写 localStorage，避免请求一个 404 端点；等 P4 建好 `PUT /api/settings/preferences/mascot` 再一次性接通。收起按钮暂用悬停浮出的小圆钮，P3 由 dock 取代。

### P3 · 助手融合（1 天）— 已回退，等重新定方案

**2026-11-26 回退**：用户要求先恢复旧版 44px 悬浮球。当前线上行为与改造前一致，桌宠退出默认位：

- `AssistantLauncher.tsx` 恢复 `<AssistantFloatingButton />`
- `MascotHost` 默认不渲染；`?mascot=1` 才挂真桌宠，`?mascot=preview` 挂切换台

已写好但被休眠的部分（保留代码，重新启用时不用重写）：桌宠点击 → `toggleAssistant()`；订阅 `useAssistantStore()`，`sending` 时切 loading 姿态 + focus 表情。

仍未做：工具级姿态（`toolCalls.status` → magnifier / worry）、面板打开时桌宠让位与焦点处理、气泡 clamp。

遗留问题（重新启用前必须先解决）：桌宠与悬浮球的默认落位重叠（同一角落、同样距底 152px）。可选路径：① 彻底替换悬浮球（旧方案）；② 只保留桌宠的贴边形态，按钮位继续留给悬浮球；③ 桌宠默认落位改到左下角或右下再上移 60px。

### P4 · 轻人格（0.5 天）

- `persona.ts`：`seed → { antenna, finish, tone, lines }`，纯函数、可单测
- 设置页新增「蜡烛仔」小节：改名（≤6 字）、显示开关、恢复默认外观
- 验收：同账号跨浏览器同一只；不同账号外貌不同；改名即时生效并持久化

### P5 · 事件联动（1 天）

只接“已发生的事实”，见下表。行情涨跌一律不进这条链路。

| 事件 | 数据来源 | 姿态 | 台词 |
|---|---|---|---|
| 助手思考 | `assistant.sending` | loading | 8 秒后才开口 |
| 工具取数 | `toolCalls.status === running` | magnifier | “我去翻一下这个指标” |
| 回答完成 | `sending: true→false` | laugh | “好啦，结论在面板里” |
| 报错 / 无 Key | error 事件 | worry | “这步卡住了，去设置里看看” |
| 盘中刷新运行 | `api.minuteRefreshStatus().running` | loading | 不开口 |
| 数据未回填 | 看板 `updated_at` 早于最近交易日 | sleepy | “这块还没数据” |
| 非交易时段 | `in_trading_hours === false` | sleepy | “今天休市，正好复盘” |

- 冷却：同类事件 5 分钟内只触发一次；切页类 2 秒自动收回
- 验收：事件表逐条手动触发；无任何行情数据进入该模块（代码审查硬性检查项）

### P6 · 两处一次性触点（0.5 天）

- `pages/Auth.tsx`：`/mascot/hello.png` → `<Mascot pose="wave" size={180} />`，保留名字与宗旨
- `pages/Onboarding.tsx` `FinishStep`：加一张 `MascotIntroCard`（“这是你的蜡烛仔，它会陪你看盘”+ 可改名入口）
- 两处都读 `intro_seen`，只出现一次
- 验收：只出现一次；跳过引导后再登录不再出现；删掉 PNG 引用后 `public/mascot/*.png` 可下线

### P7 · 移动端与降级（0.5 天）

- `useMascotAllowed()`：`≥1200×700 && (pointer: fine)`；不满足 → `hidden`（**不挂载**，不是隐藏）
- 手机端：渲染 40px 图标入口（扁平标记），位置沿用现有 FAB 的右下默认位
- 无障碍：`role="img"` + `aria-label`；`prefers-reduced-motion` 全关动画；键盘可达（Tab 聚焦、Enter 开面板）
- 验收：iPhone Safari / 窄窗口 / 触屏笔记本三种场景各过一遍

### P8 · 验收与发布（0.5 天）

- 前端 `npm run build` → `docker build -t tsp-secondary:dev .` → 替换容器（会有几十秒中断，等你点头）
- 回归清单见第 6 节；发布后 24 小时观察控制台错误与渲染耗时

## 5. 语料与人格边界

`lines.ts` 只收「事实陈述 + 状态说明 + 工具提示」三类，结构固定，不做自由生成：

```ts
export const LINES = {
  idle:    ['我一直在这儿', '慢慢看，不着急'],
  working: ['我去翻一下这个指标', '稍等，正在算'],
  done:    ['好啦，结论在面板里', '整理完了，你自己判断'],
  blocked: ['这步卡住了，去设置里看看'],
  sleepy:  ['今天休市，正好复盘', '这块还没数据'],
} as const
```

人格差异只体现在：呆毛形态 3 选 1、釉面 2 选 1、口头禅各一组（每组 2–3 句，从固定表里按 seed 取）。**语气必须平**，不做催促、不做判断、不做承诺。

硬性禁句（写完要过一遍）：任何含“涨/跌/牛/熊/必/稳赚/上车/梭哈/抄底/逃顶”的句子；任何对个股或指数走势的评价；任何“你应该…”的行动建议。

## 6. 验收清单

功能
- [ ] 桌面端打开 → 桌宠出现在上次位置，44px 或 96px 按上次形态
- [ ] 点桌宠 → AI 面板打开；再点关闭；⌘K 正常
- [ ] 拖到边缘 → 2 秒缩回，只露呆毛；悬停显形；拖回中央恢复
- [ ] 点呆毛 / 眼睛 / 腮红 / 肚子各有反应但**不重复开口**
- [ ] 助手思考 → loading；工具取数 → magnifier；回答完成 → laugh；报错 → worry
- [ ] 关闭显示 → 整只消失，只有设置页能再开
- [ ] 改名后刷新仍是新名字
- [ ] 登录页招手仔只出现一次；引导末步卡片只出现一次

视觉与合规
- [ ] 站内所有蜡烛仔均为代码渲染，`public/mascot/*.png` 无引用
- [ ] 桌宠 ≤120px，未出现在价格/K线/榜单旁边
- [ ] 无金币、无上升箭头、无涨幅图表
- [ ] 手机端只有 40px 图标，没有任何角色形象
- [ ] 气泡任何位置都不出视口（1440 / 1280 / 1920 三档实测）

性能与稳定
- [ ] 首屏 gzip 增量 ≤ 6 KB
- [ ] 桌宠挂载后 5 分钟内无持续重渲染（DevTools Performance 抽查）
- [ ] 缩放窗口 10 次位置不漂
- [ ] `prefers-reduced-motion` 开启后无动画
- [ ] 移动端 ≤768px 不挂载形象组件（React DevTools 确认没进树）

回归
- [ ] 助手面板流式输出、工具确认、⌘K、Esc 均正常
- [ ] 侧栏三态切换时桌宠不被挤压
- [ ] 暗色 / 亮色 / 跟随系统三套主题下轮廓都清楚

## 7. 回滚方案

| 层级 | 操作 |
|---|---|
| 只关形象 | preferences 里 `mascot.visible=false`（设置页开关） |
| 关整个扩展 | `custom/mascot/extension.tsx` 从扩展注册表移除（或删目录），前端回滚到图标入口 |
| 恢复旧悬浮球 | `AssistantLauncher.tsx` 加回 `<AssistantFloatingButton />` 一行 + 重启前端 |
| 代码级 | 每阶段独立 commit，`git revert <sha>` 即可回退单阶段 |

`preferences.json` 里的 `mascot` 段保留，任何回滚都不会影响登录与数据。

## 8. 风险与待决

| 风险 | 说明 | 处置 |
|---|---|---|
| 两个模块耦合 | 桌宠要 import 助手 store | 只取 3 个符号，加注释说明方向；助手侧不得反向 import 桌宠 |
| 抢位 | 已有 StockAnalysisBubble、AiReportBubble 也记位置 | 桌宠贴边态优先级最低，被其它浮层覆盖时自动缩回 |
| 拖拽体验 | 96px 面积比 44px 大，容易误触 | 拖拽阈值提到 8px；点击与拖拽分离判定 |
| 形象失真 | 用户后续改 SVG 可能导致片段不匹配 | 导出脚本进 `brand-2026/mascot/`，与站点片段同源生成 |
| 大屏判定 | 触屏笔记本 pointer 可能报 coarse | 用 `any-pointer: fine` 兜底，避免误伤 |
| 工期 | 单人 6 天左右 | 可只做 P0–P3（3.5 天）先上线，P4–P7 跟进 |

需要你点头的两件事：
1. 是否接受“桌宠替换悬浮球”后，助手入口减少为三种（桌宠 / ⌘K / 面板内返回）——默认接受。
2. P8 需要重建镜像，会有几十秒站点中断，安排在什么时候。

## 9. 排期

| 阶段 | 内容 | 工期 | 累计 |
|---|---|---|---|
| P0 | 资产与骨架 | 0.5d | 0.5 |
| P1 | 渲染内核 | 1d | 1.5 |
| P2 | 三态与持久化 | 1.5d | 3.0 |
| P3 | 助手融合 | 1d | 4.0 |
| P4 | 轻人格 | 0.5d | 4.5 |
| P5 | 事件联动 | 1d | 5.5 |
| P6 | 两处触点 | 0.5d | 6.0 |
| P7 | 移动端与降级 | 0.5d | 6.5 |
| P8 | 验收发布 | 0.5d | 7.0 |

里程碑：**P3 结束（4 天）即可对外说“桌宠上线”**，P4–P6 是把它从“换皮悬浮球”变成“一只你的蜡烛仔”。

## 10. 提交约定

- 每阶段一个 commit，信息格式：`feat(mascot): P2 三态与位置持久化`
- 同步更新本文件的状态行与该阶段小节（`— 已落地` / `— 延期`）
- 不把 `preview/`、`png/` 等 gitignore 资产混进提交
