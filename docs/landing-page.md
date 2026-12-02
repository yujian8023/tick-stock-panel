# 宣传首页实施记录

> 日期：2026-12-03 ｜ 范围：`beta.lazhuzai.com` 游客首屏与登录入口衔接
> 入口：`frontend/src/pages/Landing.tsx`
> 规划：`docs/landing-page-plan.md`

## 一、目标与结果

**问题**：未登录访问 `/` 会被全局 401 拦截到 `/login`，用户先看到登录 / 注册表单，看不到产品能力。

**结果**：游客访问 `/` 直接看到宣传首页；登录用户访问 `/` 仍进入原有工作台看板。首页只讲能力、口径与定位，不出现价格、套餐、会员、升级、付费、额度等收费内容。

## 二、路由与入口

### 2.1 `PublicRoot`

`frontend/src/router.tsx` 在根路由外包一层 `PublicRoot`：

1. 调用公开接口 `GET /api/accounts/status`，query key `['account-status-public']`，`staleTime: 0`、`refetchOnMount: 'always'`、`retry: false`。
2. 状态接口报错：放行原有 `children`，保持旧行为。
3. 状态未返回：显示 Logo 加载页。
4. `authenticated=false` 且 `location.pathname === '/'`：渲染 `<Landing />`。
5. 其他情况：沿用 `<OnboardingGuard><Layout /></OnboardingGuard>`。

深层链接（`/financials` 等）不经过 Landing 分支；未登录时仍由全局 401 拦截跳 `/login?redirect=...`，登录成功后回到原路径。

### 2.2 其他入口

- `frontend/src/pages/Auth.tsx`：登录 / 注册页左上角新增「返回首页」，链接 `/`。
- `frontend/src/components/Layout.tsx`：登出逻辑由 `navigate('/login')` 改为 `navigate('/')`；登出前 `qc.clear()` 会清掉 `account-status-public` 缓存，回 `/` 后重新查询并渲染 Landing。

## 三、页面结构

`Landing.tsx` 单文件实现，不引入 ECharts：

1. **顶部导航**：Logo、内测中、锚点导航、登录、开始使用；移动端抽屉菜单。
2. **Hero**：眉标「面向 A 股散户 · 内测中 · 每个结论可复验」、H1「红绿都看得懂，涨跌都算得清。」、副标、两个 CTA、信任条；右侧透明底 3D 蜡烛仔 + 市场环境实拍卡 + 「强势 73」浮动小卡。
3. **四张能力卡**：看清市场、研究个股、验证想法、盯住变化。
4. **研究闭环四步**：看市场、找标的、验策略、盯变化，各配 16:10 beta 实拍截图。
5. **AI 助手区**：宁德时代十大股东示例对话；三条边界为「不编数」「可核对取数」「只摆事实与口径，买卖决定留给你」。
6. **数据与口径**：数据可追溯、盘后自动更新、口径公开、股票 + ETF。
7. **FAQ 5 条**：原生 `<details>`。
8. **末屏 CTA**：「把工具递给你，把判断还给你。」+ 开始使用 / 登录。
9. **页脚**：品牌、功能入口、免责声明、版权。

视觉规范：

- 底色 `#0B0C10`，区块 `#121318`，紫 `#8B5CF6`，金 `#D8B25A`；
- 涨红 `#F04438` / 跌绿 `#12B76A` 仅用于价格与状态展示；
- 首屏网格背景、紫 / 金辉光，吉祥物 6s 缓慢浮动；
- `IntersectionObserver` 做 12px 上移淡入，尊重 `prefers-reduced-motion`；
- 图片 `loading="lazy"`，首屏只加载吉祥物与市场环境一张图；
- `.landing-page` 作用域样式写在 `frontend/src/index.css` 末尾，不影响工作台主题。

## 四、图片资产

目录：`frontend/public/landing/`

| 文件 | 内容 | 尺寸 |
| --- | --- | --- |
| `mascot-hero.png` | 3D 蜡烛仔，透明底 | 720×720 |
| `market-regime.png` | 市场环境：强势 73、四维拆解、状态时间轴 | 1216×760 |
| `market-cycle.png` | 情绪周期：修复第 44 天、首板 55 家、晋级率 18% | 1216×760 |
| `financials.png` | 宁德时代 300750 财务页：财务质量 100、EPS 14.13、ROE 17.64% | 1216×760 |
| `backtest.png` | 布林突破回测：总收益 +0.07%、超额 +8.28%、最大回撤 -1.56% | 1216×760 |
| `abnormal.png` | 异动监控：324 条、72 涨停、36 炸板、191 放量 | 1216×760 |

截图从 beta 实拍：CDP 设 `1440×900`、`captureBeyondViewport=True` 得到 2880×1800 Retina 图，再用 ffmpeg `crop=2432:1520:448:0,scale=1216:760` 去掉 224 CSS px 侧栏并统一比例。截图均裁掉完整邮箱、自选列表等个人信息；保留右下角 AI 助手悬浮球。图下标注「截图来自 beta 工作台，示例数据；仅演示功能，不代表未来表现」。

## 五、SEO

`frontend/index.html`：

- title：`蜡烛仔 AI · A股量化工作台`
- description 与 `og:description`：`蜡烛仔 AI 是给散户用的 A 股量化工作台：市场指标、策略选股、因子回测、模拟盘、盯盘监控与 AI 研究助手。口径公开，每个结论都能自己验证。`
- `og:type=website`、`og:title` 已补。

文案已去掉「数据本地」「不荐股」；首页用「数据可追溯」「口径公开」替代。

## 六、部署

`scripts/local_deploy.sh` 原逻辑只拷贝 `frontend/dist/index.html` 与 `frontend/dist/assets`，导致 `dist/landing/` 等 public 顶层目录未进容器，线上图片全部 404。

现改为整目录覆盖：

```bash
docker cp frontend/dist/. "$NAME":/app/static/
```

覆盖 `index.html`、`assets`，同时同步 `landing/`、`mascot/`、`favicon.svg` 等 public 资源。容器内静态目录为 `/app/static`（`STATIC_DIR`）。

## 七、验收

### 已通过

- `npx tsc --noEmit`：通过。
- `npm run build`：成功，仅有常规 >500kB chunk 警告。
- `./scripts/local_deploy.sh --fe-only`：健康检查就绪。
- 游客 `/`：渲染 Landing；首屏、能力卡、闭环、AI、数据、FAQ、末屏、页脚均可见。
- 图片：`mascot-hero.png`、`market-regime.png`、`market-cycle.png`、`financials.png`、`backtest.png`、`abnormal.png` 均返回 200 并正常解码。
- 登录用户 `/`：仍进入工作台看板，侧栏与总览正常。
- 游客访问 `/financials`：跳到 `/login?redirect=%2Ffinancials`，未被首页截断。
- 移动端 375px：`innerWidth=375`、`scrollWidth=375`，无横向滚动；Hero 上下堆叠，能力卡单列，抽屉菜单可打开。
- 首页文案：不出现「价格 / 套餐 / 会员 / 升级 / 付费 / 免费版 / 专业版 / 额度」；「不荐股」类表述已改为中性边界表达。

### 说明

- 首页截图使用 beta 示例数据，页脚保留「仅供学习研究，不构成投资建议。历史回测不代表未来表现。」免责声明。
- 回测截图保留真实结果 `+0.07%`，没有换成更漂亮但不可复现的数字；以「示例数据、不代表未来」标注。
- Auth 页原有「免费版，可随时升级」不在首页范围，本次未改。

## 八、后续可选

- 首屏 3D 吉祥物与实拍卡的叠放比例、遮挡关系可继续微调。
- 分享卡片 1200×630 尚未单独出图。
- 若要求全站清理收费措辞，需要另开范围处理 Auth 页副标题。

## 九、留痕

- 代码、图片资产与文档：2026-12-03 提交到 `main`。
- 镜像 tag：`tsp-secondary:dev-20261203-landing`（由运行中的 `tsp` 容器固化，包含 `/app/static/landing`）。
- 后续重建容器时使用该 tag，避免 `--fe-only` 写入的静态文件丢失。
