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
- `railMode`（图标条）下整块本就不渲染，行为不变；
- 后端 `/api/capabilities` 未加权限，只是不再渲染该入口（如其后要对普通用户也屏蔽数据，可再补后端校验）。

## 验证

- 管理员视角（浏览器实测，重启后刷新页面）：`[aria-label^="数据源能力"]` 元素存在，label 为 `数据源能力 5/7 可用, 点击前往数据源配置`；`/admin/users`、`/data` 菜单同时存在，角色判定一致；
- 免费账号 `evilson8023@163.com`（id=29）`GET /api/accounts/me` 返回 `role=free, is_admin=false`，因此 `me?.role === 'admin'` 不成立，徽标与分隔线不渲染；
- 构建产物入口 `index-DEPhZje0.js` 已部署。
