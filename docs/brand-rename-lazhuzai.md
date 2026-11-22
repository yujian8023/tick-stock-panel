# 品牌名统一：Tick Stock Panel → 蜡烛仔 AI

**日期**：2026-11-22
**范围**：仓库内所有**用户可见的品牌位**统一为「蜡烛仔 AI」；技术标识（仓库地址、镜像名、请求头、MCP server 名、上游版权）全部保留。

## 一、为什么只改「展示名」

项目已完成一轮品牌升级（`brand-2026/` 为现行资产，品牌名「蜡烛仔 AI」，一句话「一支会说话的 K 线」）。浏览器标题、favicon、`Logo.tsx`、侧栏品牌块、登录页此前已落地，残留只剩文案层与打包元数据。

改名的边界按两条线划分：

- **改**：用户能看到的、屏幕阅读器能读到的、发行物属性面板里显示的名字。
- **不改**：会被外部系统/脚本依赖的机器标识，改了会直接坏功能（更新检查、镜像拉取、出站请求识别、MCP 客户端配置），以及 MIT 版权行。

## 二、改动清单（19 个文件，35 行）

### 前端界面

| 文件 | 位置 | 改前 | 改后 |
| --- | --- | --- | --- |
| `frontend/src/pages/Onboarding.tsx` | 107 | `<span>Tick Stock Panel</span>` | `蜡烛仔 AI` |
| `frontend/src/pages/Onboarding.tsx` | 227 | `欢迎使用 TSP` | `欢迎使用蜡烛仔 AI` |
| `frontend/src/pages/Branding.tsx` | 28/33/43/53/63 | 注释 + 4 张风格卡 `name` | `蜡烛仔 AI` |
| `frontend/src/pages/Branding.tsx` | 88 | `subtitle="名字保持 Tick Stock Panel…"` | `名字统一为「蜡烛仔 AI」…` |
| `frontend/src/pages/Branding.tsx` | 38/48/58/68 | `tracking-[0.10/0.18/0.08/0.12em]` | `0.04/0.06/0.02/0.05em` |
| `frontend/src/pages/Auth.tsx` | 216 | `<h1>蜡烛仔</h1>` | `<h1>蜡烛仔 AI</h1>` |

字距调整的原因：原字距按英文长词设计（`Tick Stock Panel`），换成 4 个汉字后 `0.18em` 会把字撑散，按中文重新收紧，卡片宽度不变。

### 后端用户可见文案

| 文件 | 位置 | 内容 |
| --- | --- | --- |
| `backend/app/api/accounts.py` | 155 / 158 | 邮件正文「你正在重置「蜡烛仔 AI」账号密码」/「欢迎使用「蜡烛仔 AI」」 |
| `backend/app/api/accounts.py` | 193 / 300 / 347 | 邮件主题「【蜡烛仔 AI】邮箱验证码」/「【蜡烛仔 AI】重置密码验证码」 |
| `backend/app/main.py` | 102 | 启动日志 `蜡烛仔 AI v%s starting (mode=%s)` |
| `backend/app/main.py` | 449 | FastAPI `title="蜡烛仔 AI"`（影响 `/docs` 页头与 `openapi.json`） |
| `backend/app/custom/assistant/prompt.py` | 12 | 「你是蜡烛仔 AI 的本地行情数据分析助手…」 |
| `backend/app/services/ai_provider.py` | 967 | `You are the local AI provider for 蜡烛仔 AI.` |
| `backend/app/__init__.py` | 1 | docstring `"""蜡烛仔 AI backend."""` |
| `scripts/upgrade_check.py` | 94 | 打印标题「蜡烛仔 AI 二开升级预检」 |

### 打包与发布元数据

| 文件 | 位置 | 改动 |
| --- | --- | --- |
| `packaging/tsp.spec` | 230 | `CFBundleName: 蜡烛仔 AI`（macOS 应用显示名） |
| `packaging/tsp.iss` | 2 / 22 | 注释 + `MyAppNameEN "蜡烛仔 AI"` |
| `.github/workflows/release.yml` | 191 | DMG `--volname "蜡烛仔 AI"` |

产物文件名（`TSP-*.dmg`、`tickflow-*.exe`）**未改**，避免打断既有下载链接。

### 文档叙述

| 文件 | 改动 |
| --- | --- |
| `README.md` | 标题「TSP · A股智能量化工作台」→「蜡烛仔 AI · A股量化工作台」，正文产品名同步 |
| `CONTRIBUTING.md` | 标题 →「蜡烛仔 AI 贡献指南」 |
| `README_SECONDARY_DEV.md` | 「在 TSP（tick-stock-panel）…」→「在蜡烛仔 AI（上游 tick-stock-panel）…」 |
| `docs/secondary-development.md` | 「请在 Tick Stock Panel 当前仓库中实现」→「请在蜡烛仔 AI 当前仓库中实现」 |
| `examples/open-api/README.md` | 「接入 tick-stock-panel 核心能力」→「接入蜡烛仔核心能力」 |
| `做T分时信号-A档需求.md` | 「定位：tick-stock-panel 二开功能需求」→「定位：蜡烛仔二开功能需求」 |

文档里的仓库 URL、镜像名、`cd tick-stock-panel` 保持不变。

## 三、刻意保留的旧名（及原因）

| 位置 | 旧值 | 保留原因 |
| --- | --- | --- |
| `frontend/src/lib/updateCheck.ts:16` | `UPDATE_REPO = 'shy3130/tick-stock-panel'` | GitHub 实际仓库路径，改则在线更新检查全部失效 |
| `backend/app/services/ext_pull.py:37` | `X-TSP-Client: tick-stock-panel` | 出站请求头，服务端/插件可能据此识别来源 |
| `mcp-server/src/tsp_mcp_server/server.py:25` | MCP server 名 `tick-stock-panel` | 改了会让已配置的 MCP 客户端找不到服务 |
| `LICENSE:3` | `Copyright (c) 2026 tick-stock-panel contributors` | 上游 MIT 版权声明，法律层面必须保留 |
| `README.md` / `docs/*` | `github.com/shy3130/tick-stock-panel`、`ghcr.io/shy3130/tick-stock-panel`、Trendshift 徽章 | 真实可访问地址，改名即 404 |
| `docs/features.md:184` | `X-TSP-Client: tick-stock-panel` 说明段 | 描述的是真实请求头，属技术文档 |
| `brand/`、`packaging/tickflow-logo.svg` | 旧方括号 + K 线图形、`aria-label="Tick Stock Panel"` | 历史品牌资产，`brand-2026/README.md` 已明确保留作回滚方案 |
| `brand-2026/README.md:3`、`brand-2026/品牌手册.html` | 「原 TSP / Tick Stock Panel」 | 描述品牌沿革，删掉会让读者不知道从哪来 |

## 四、未处理项（明确不做）

- **`brand/*.svg` 图形内的品牌字**：字形已路径化（无 `<text>` 节点），换名需重绘，不是文本替换能解决的。站内实际使用的是 `Logo.tsx` 的蜡烛仔标记，这批 SVG 仅作历史留存。
- **`packaging/` 的 `icon.ico` / `icon.icns`**：仍是旧标图形，属 `brand-2026/mascot/README.md` 的「尚未落地」项，与本轮文案改名分开做。
- **UI 主色仍是紫 `#8B5CF6`**：品牌红 `#D8392E` 只用在品牌区，这一条同样另立议题。

## 五、验证记录

| 项目 | 方法 | 结果 |
| --- | --- | --- |
| Python 语法 | `ast.parse` 逐个解析 6 个改动文件 | 全部 OK |
| 前端构建 | `npm run build` | ✓ built in 12.73s |
| 构建产物旧名残留 | `grep -rl "Tick Stock Panel" frontend/dist` | 0 个文件 |
| 构建产物新名 | `grep -o "蜡烛仔 AI" dist/assets/*.js` | 8 处；`Onboarding-*.js` 含「欢迎使用蜡烛仔 AI」 |
| 服务健康 | 部署后 `kill 1`，轮询 `/health` | 24s 后 200 |
| 启动日志 | `docker logs` | `蜡烛仔 AI v0.3.3 starting (mode=free)` |
| API 文档标题 | `curl /docs`、`curl /openapi.json` | `蜡烛仔 AI - Swagger UI` / `info.title = 蜡烛仔 AI` |
| 容器内邮件文案 | `docker exec grep` `accounts.py` | 5 处均为「蜡烛仔 AI」 |
| 页面实测 | 浏览器打开 `/branding`、`/onboarding` | 页面文本 `Tick Stock Panel` 出现 0 次、`TSP` 0 次；品牌页 4 卡均显示「蜡烛仔 AI」，中文未撑破卡片 |
| 引导页第 5 步欢迎语 | 构建产物字符串核对（管理员已完成引导，未点「继续」以免改动引导状态） | `Onboarding-apqMPAvx.js` 中含「欢迎使用蜡烛仔 AI」 |

## 六、补充复核：邮件与通知（2026-11-22 用户复查）

用户复查「邮箱验证里的品牌名改了没有」时，逐条核对了全部发信路径：

| 路径 | 位置 | 结论 |
| --- | --- | --- |
| 注册验证码邮件 | `accounts.py` 主题「【蜡烛仔 AI】邮箱验证码」 | 已改（首轮） |
| 登录未验证重发 | 同上 `:300` | 已改（首轮） |
| 重置密码邮件 | `accounts.py` 主题「【蜡烛仔 AI】重置密码验证码」 | 已改（首轮） |
| 邮件正文 | `_code_email_body()` 两种模板 | 已改（首轮）；容器内实跑确认正文为「欢迎使用「蜡烛仔 AI」」/「你正在重置「蜡烛仔 AI」账号密码」 |
| 前端验证提示 | `Auth.tsx` 的「验证码已发送至你的邮箱」等 | 原本不含品牌名，无需改动 |
| **邮件兜底主题** | `services/email_adapter.py:68` `"TickFlow 通知"` | **本轮补改** → `"蜡烛仔 通知"`；仅在调用方未传 subject 时生效 |
| **监控告警通知标题** | `services/quote_service.py:1954` `f"TickFlow · {source_label}"` | **本轮补改** → `f"蜡烛仔 · {source_label}"`，应用内通知/系统通知显示为「蜡烛仔 · 价格预警」等 |
| 每日复盘邮件 | `daily_pipeline.py` 主题「每日复盘」 | 不含品牌，无需改 |
| 测试推送 | `settings.py` 主题由前端传入 | 不含品牌，无需改 |

**边界澄清**：`TickFlow` 在 README、`docs/configuration.md`、`data_providers/*`、`capabilities.py` 等处指**第三方数据源**（TickFlow SDK / 数据服务 / 档位），是本项目的上游供应商，不是本产品旧品牌，一律保留。

## 七、部署与回滚

- 前端：`docker cp frontend/dist/. tsp:/app/static/`（无需重启）
- 后端：`docker cp backend/app/... tsp:/app/app/...` + `docker exec tsp sh -c "kill 1"`，约 24s 恢复
- 回滚：`git revert <本次提交>` 后重跑同一套部署命令即可；品牌资产与旧图形未删除，可随时切回 `brand/`
