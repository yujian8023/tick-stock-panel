# AI 多模型：模型库与一键切换（2026-12）

## 背景

原先 AI 只有一套配置（`data/user_data/secrets.json` 里的 `ai_provider / ai_base_url / ai_api_key / ai_model ...`），
换模型必须手改地址、Key、模型名，旧值被覆盖、无法回退。本次把它升级为「模型库」：

- 管理员可保存最多 20 个模型；
- 任选一个设为当前模型，**切换立即生效，无需重启**；
- 老的单套配置在首次打开页面时自动迁移为「默认模型」，不丢配置。

默认口径为**全局唯一当前模型**：所有 AI 能力（报告、助手、挖掘、复盘等）共用同一个启用模型，
未做「按用途分别绑定」。`ai_user_agent`、`ai_round_checkpoint` 属于运行行为，仍是全局项，不随模型切换。

## 存储结构

仍然只写 `data/user_data/secrets.json`（0600），新增两个键：

```json
{
  "ai_profiles": [
    {
      "id": "p_xxxxxxxxxx",
      "name": "DeepSeek 主力",
      "ai_provider": "openai_compat",
      "ai_base_url": "https://api.deepseek.com",
      "ai_api_key": "sk-...",
      "ai_model": "deepseek-v4-pro",
      "ai_reasoning_effort": "high",
      "ai_codex_model": "",
      "ai_codex_command": "codex",
      "ai_codex_reasoning_effort": "",
      "ai_max_output_tokens": 16384,
      "ai_context_window": 128000,
      "created_at": "2026-12-04T12:00:00+08:00",
      "updated_at": "2026-12-04T12:00:00+08:00"
    }
  ],
  "ai_active_profile_id": "p_xxxxxxxxxx"
}
```

`ai_active_profile_id` 为空串表示「没有启用模型」，此时回落到旧单套配置（兼容未迁移环境）。

## 运行时读取优先级

`backend/app/secrets_store.py`：

| 函数 | 顺序 |
| --- | --- |
| `get_ai_key()` | 启用模型 → `ai_api_key` → `.env` |
| `get_ai_config(key)` | 启用模型（仅模型字段）→ `ai_*.key` → config |
| `get_ai_config_int(key)` | 启用模型 → `ai_*.key` → config |

关键约束：**启用模型的字段为空时直接返回空，不拿旧配置兜底**，避免切换后混入上一个模型的地址或模型名。
只有 `_PROFILE_KEYS` 之外的键（`ai_user_agent`、`ai_round_checkpoint`）才走全局配置。

`ai_provider.current_codex_model()` 改为走 `get_ai_config`，并保留「旧版本 codex 用 `ai_model`」的回退，
仅在 provider 为 `codex_cli` 且没有 `ai_codex_model` 时生效。

因为 `current_ai_provider / current_ai_model / current_openai_model / current_ai_max_output_tokens /
current_ai_context_window / generate_ai_text / 助手流式` 都经由这几个读取函数，接入点无需逐个改造。

## API

均挂在 `/api/settings` 下，写操作由 `main.py` 的 `_ADMIN_ONLY_WRITE_PREFIXES`（含 `/api/settings/ai`）自动限制为管理员。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/ai/profiles` | 模型列表（Key 脱敏）+ `active_id`；首次调用会做旧配置迁移 |
| POST | `/ai/profiles` | 新增；`activate=true` 或当前无启用模型时自动启用 |
| PUT | `/ai/profiles/{id}` | 编辑；`api_key` 留空表示沿用原 Key |
| DELETE | `/ai/profiles/{id}` | 删除；删的是启用模型时，顺位启用最近更新的一个，没有则回落旧配置 |
| POST | `/ai/profiles/{id}/activate` | 切换当前模型 |

兼容处理：

- `POST /api/settings/ai`（旧单配置入口）在存在启用模型时，会把同样的字段**写回该模型**，
  避免旧客户端/旧书签改完「看着保存成功其实被启用模型盖住」；`user_agent`、`round_checkpoint` 仍写全局。
- `DELETE /api/settings/ai` 同时调用 `ai_profiles.clear_all()`，清空模型库与旧配置。

校验规则（`backend/app/services/ai_profiles.py`）：

- 名称必填（≤40 字）；
- provider 仅 `openai_compat / openai / codex_cli`；
- 非 Codex 必填 `base_url`、`model`、`api_key`；Codex 不需要 Key，命令只允许默认 `codex`；
- 地址走 `normalize_openai_base_url`，与单配置入口一致（保留 `/v4` 等版本段）；
- `max_output_tokens / context_window` 必须为正整数；
- 最多 20 个模型。

## 前端

`frontend/src/pages/settings/AI.tsx` 改为两块：

1. **模型库**：卡片列表展示名称、供应商、模型、脱敏 Key、「使用中」徽标，支持切换 / 编辑 / 删除 / 新增。
2. **模型表单**：编辑选中模型（新建时标题为「新增模型」），保存时新增走 `create(activate=true)`，
   编辑走 `update`；编辑未启用模型会明确提示「保存不会切换当前模型」。
3. **全局运行设置**：User-Agent 与助手轮次检查点单独保存，不改模型字段。
4. 表单里的「保存并测试」= 保存当前表单 → 必要时启用 → 调 `POST /api/strategies/ai/test`；
   连接状态卡片的「测试当前模型」只测已启用模型，不写配置。

`frontend/src/lib/api.ts` 新增 `AiProfile / AiProfilesState / AiProfileInput` 类型与 5 个方法。

## 验证

- 新增 `backend/tests/test_ai_profiles.py` 18 例：CRUD、首个模型自动启用、切换、脱敏、旧配置迁移幂等、
  Key 留空沿用、删除启用项顺位、删除最后一个回落旧配置、上限、非法入参、悬空 `active_id`、
  启用模型缺数值字段时用默认值而非旧配置；compat 模型不允许保存成无 Key 状态。
- 新增 `backend/tests/test_ai_profiles_api.py` 4 例：HTTP 层 CRUD/切换/脱敏、参数校验与 404、
  旧 `POST /ai` 写回启用模型且全局 UA 仍生效、`DELETE /ai` 清空模型库（合计 22 例通过）。
- 回归：`tests/test_ai_provider.py` 等 AI 相关用例中，除容器缺 `pytest-asyncio` 导致的 `async def` 用例失败外，
  其余通过；全量 `tests/test_*.py` 失败项均为既有环境问题（无 pytest-asyncio、401 会话、缓存/数据依赖），
  未出现指向 `ai_profiles / get_ai_config / secrets_store` 的失败。
- 迁移实测：复制线上 `secrets.json` 到临时目录，仅改 `settings.data_dir` 后调用 `list_public()`：
  识别出原配置（MiniMax），生成「默认模型」并设为启用；第二次调用 `migrated_legacy=false`；原文件 sha256 未变。
- 部署：`docker cp` 后端 4 个文件 + 前端 `dist`，重启 `tsp`；`GET /` 200，`/api/settings/ai/profiles` 未登录返回 401
  （登录后由前端读取），路由表中已注册 5 个 profile 端点。

## 已知限制

- 「测试连接」只能测当前启用模型，尚未支持对未启用模型单独测试（会先保存并切换再测）。
- 迁移在首次 `GET /api/settings/ai/profiles` 时写一次 `secrets.json`（幂等），属于预期行为。
- 未做按用途（报告/助手/挖掘）分别绑定模型；若需要，需在 profile 之上再加一层用途绑定。
