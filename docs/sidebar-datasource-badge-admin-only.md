# 侧栏「数据源能力」徽标改为仅管理员可见（2026-11-20）

## 需求

侧栏底部的「数据源能力」徽标（5 个能力方格 + `可用/总数`）只让管理员看到；普通用户隐藏，避免把数据源与能力路由细节暴露给终端用户。

## 改动

`frontend/src/components/Layout.tsx`（约 982–997 行）：

```diff
 {!railMode && (
   <div className="mt-2.5 border-t border-border/60 pt-1">
-    <DataSourceHealthBadge matrix={matrix} />
-    <div className="mx-2 border-t border-border/45" aria-hidden="true" />
+    {me?.role === 'admin' && (
+      <>
+        <DataSourceHealthBadge matrix={matrix} />
+        <div className="mx-2 border-t border-border/45" aria-hidden="true" />
+      </>
+    )}
     <AIConfigBadge ... />
   </div>
 )}
```

要点：

- 角色来源沿用页面已有的 `me`（`GET /api/accounts/me` → `user.role`），与「用户管理」入口同一判据；
- 徽标与它下方的分隔线一起隐藏，避免非管理员侧栏出现一条空分隔线；
- `AIConfigBadge`（AI 配置状态）对所有角色保留，未改；
- `railMode`（图标条）下整块本就不渲染，行为不变。

## 后端收口（2026-11-20 追加）

仅靠前端隐藏不够：普通用户直接调接口仍能拿到能力矩阵。补齐后端校验：

`backend/app/api/settings.py`

```diff
-@router.get("/capability-matrix")
-def get_capability_matrix() -> dict:
+@router.get("/capability-matrix")
+def get_capability_matrix(_: dict = Depends(require_admin)) -> dict:
```

前端同步改为「非管理员不请求」，避免 403 触发全局错误提示：

- `lib/useSharedQueries.ts`：`useCapabilityMatrix(enabled = true)`，把 `enabled` 透传给 `useQuery`；
- `components/Layout.tsx`：调用点移到 `me` 之后，传 `me?.role === 'admin'`；
- `components/AdjFactorSyncGate.tsx`：同样按 `me?.role === 'admin'` 控制 `enabled`；拿不到矩阵时沿用既有 fail-open（不拦截同步）。

未收口的接口及原因：

| 接口 | 处理 | 原因 |
|---|---|---|
| `GET /api/capabilities` | 保持开放 | `StockPanel` / `DepthConfigCard` / `Monitoring` / `DataSources` 用它做功能门控（TickFlow 档位视角），普通用户正常使用需要 |
| `POST /api/capabilities/redetect` | 已受全局写闸保护 | `/api/capabilities/` 在 `_ADMIN_ONLY_WRITE_PREFIXES` 中，非管理员 POST 直接 403 |

## 验证（后端）

| 请求 | 结果 |
|---|---|
| `GET /api/settings/capability-matrix` 未登录 | **401** `{"detail":"未登录或会话已过期"}` |
| 同上 + 免费账号 `evilson8023@163.com`（free, id=29） | **403** `{"detail":"无管理员权限"}` |
| 同上 + 管理员 `462806137@qq.com`（admin, id=1） | **200** `application/json` 3182B，`capabilities` 7 项 |

## 验证（前端，浏览器实测）

管理员视角（`index-geNY9V-Q.js`）：

- `[aria-label^="数据源能力"]` 存在，label = `数据源能力 5/7 可用, 点击前往数据源配置`；
- `GET /api/settings/capability-matrix` 返回 **200**（约 2.99KB）。

免费账号视角（浏览器内用临时账号 `permprobe.verify@local.test` 登录，验证后已删除该账号与其会话）：

- 徽标不渲染，页面文本中「数据源能力」0 处命中；
- `/admin/users` 等管理员菜单同时消失；
- 刷新后最近 120 条网络请求（含 58 条 `/api/` 请求）中 `capability-matrix` 命中 **0** —— 确认前端根本没有发起该请求。

验证完成后已重新登录管理员账号，侧栏徽标恢复；`users.db` 已备份为 `users.db.bak-20261120`，临时账号 `id=30` 与 2 条会话记录已删除，`users` 最大 id 回到 29。

