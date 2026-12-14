"""AI 助手 HTTP 端点 — 薄层: 参数校验 + 流式响应映射。

POST /api/custom/assistant/chat      NDJSON 事件流(协议见模块 __init__)
GET  /api/custom/assistant/status     供应商配置状态(前端门控展示)
GET  /api/custom/assistant/suggests   空会话快捷指令
POST /api/custom/assistant/actions/{call_id}/decision
                                     动作工具确认/拒绝(确认卡按钮回调)
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.custom.assistant import actions as assistant_actions
from app.custom.assistant import roles as assistant_roles
from app.custom.assistant import store as assistant_store
from app.custom.assistant import tools as assistant_tools
from app.custom.assistant.chat_service import chat_stream
from app.services.ai_provider import (
    ai_configured,
    current_ai_model,
    current_ai_provider,
    is_codex_cli_provider,
)
from app.services.ndjson_heartbeat import with_heartbeat


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20000)


class AssistantContext(BaseModel):
    page: str = Field(default="", max_length=100)
    symbol: str = Field(default="", max_length=32)
    route: str = Field(default="", max_length=120)
    page_data: dict[str, str | int | float | bool | None] = Field(default_factory=dict, max_length=12)


class ChatRequest(BaseModel):
    messages: list[HistoryMessage] = Field(min_length=1, max_length=200)
    context: AssistantContext | None = None
    session_id: str = Field(default="", max_length=64)


class ActionDecisionRequest(BaseModel):
    approve: bool


class SessionPayload(BaseModel):
    """前端会话完整结构；服务端按 user_id upsert。"""
    id: str = Field(min_length=1, max_length=64)
    title: str = Field(default="新对话", max_length=80)
    createdAt: float | None = None
    updatedAt: float | None = None
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=200)


class MemoryPayload(BaseModel):
    key: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="explicit", max_length=16)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    source: str = Field(default="", max_length=200)
    expires_at: float | None = None


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/custom/assistant", tags=["custom-assistant"])

    @router.post("/chat")
    async def chat(request: Request, req: ChatRequest):
        engine = getattr(request.app.state, "strategy_engine", None)
        repo = getattr(request.app.state, "repo", None)
        data_dir = str(repo.store.data_dir) if repo is not None else None
        context = req.context.model_dump() if req.context else None
        # 当前登录用户(中间件注入) — 用于 AI 工具角色过滤与配额
        current_user = getattr(request.state, "user", None)
        # P1-4: 每轮 AI 对话消耗 ai_daily 配额(未登录/管理员不限)
        from app.api.quota import require_quota
        require_quota(request, "ai_daily")

        async def gen():
            async for line in with_heartbeat(chat_stream(
                history=[m.model_dump() for m in req.messages],
                context=context,
                engine=engine,
                data_dir=data_dir,
                repo=repo,
                quote_service=getattr(request.app.state, "quote_service", None),
                depth_service=getattr(request.app.state, "depth_service", None),
                capabilities=getattr(request.app.state, "capabilities", None),
                financial_scheduler=getattr(request.app.state, "financial_scheduler", None),
                user=current_user,
                session_id=req.session_id,
            )):
                yield line + "\n"

        return StreamingResponse(
            gen(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )


    # ── 用户级会话（P0）────────────────────────────────────────────

    @router.get("/sessions")
    def list_sessions(request: Request, limit: int = 20) -> dict:
        user = getattr(request.state, "user", None)
        return {"sessions": assistant_store.list_sessions(user, limit=limit)}

    @router.put("/sessions/{session_id}")
    def put_session(session_id: str, req: SessionPayload, request: Request) -> dict:
        if req.id != session_id:
            raise HTTPException(status_code=400, detail="session_id 与 body.id 不一致")
        user = getattr(request.state, "user", None)
        try:
            saved = assistant_store.save_session(user, req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "session": saved}

    @router.get("/sessions/{session_id}")
    def get_session(session_id: str, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        session = assistant_store.get_session(user, session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="会话不存在")
        return {"session": session}

    @router.delete("/sessions/{session_id}")
    def delete_session(session_id: str, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        deleted = assistant_store.delete_session(user, session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="会话不存在")
        return {"ok": True}

    # ── 用户级记忆（P0 先落 API，后续 P1 接 UI）──────────────────

    @router.get("/memory")
    def list_memory(request: Request) -> dict:
        user = getattr(request.state, "user", None)
        return {"memory": assistant_store.list_memory(user)}

    @router.put("/memory")
    def put_memory(req: MemoryPayload, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        saved = assistant_store.set_memory(
            user, key=req.key, value=req.value, kind=req.kind,
            confidence=req.confidence, source=req.source, expires_at=req.expires_at,
        )
        return {"ok": True, "memory": saved}

    @router.delete("/memory/{key}")
    def delete_memory(key: str, request: Request) -> dict:
        user = getattr(request.state, "user", None)
        if not assistant_store.delete_memory(user, key):
            raise HTTPException(status_code=404, detail="记忆不存在")
        return {"ok": True}

    @router.get("/capabilities")
    def capabilities(request: Request) -> dict:
        user = getattr(request.state, "user", None)
        return assistant_roles.capability_snapshot(user)

    @router.get("/status")
    def status() -> dict:
        configured = ai_configured()
        return {
            "configured": configured,
            "provider": current_ai_provider(),
            "model": current_ai_model(),
            "supports_tools": configured and not is_codex_cli_provider(),
        }

    @router.get("/suggests")
    def suggests() -> dict:
        return {"suggests": assistant_tools.QUICK_SUGGESTS}

    @router.post("/actions/{call_id}/decision")
    async def action_decision(call_id: str, req: ActionDecisionRequest) -> dict:
        """确认卡回调: 唤醒挂起中的动作工具(批准执行或拒绝)。"""
        action = await assistant_actions.registry.resolve(call_id, req.approve)
        if action is None:
            raise HTTPException(status_code=404, detail="确认请求不存在或已过期")
        return {"ok": True, "call_id": call_id, "decision": "approved" if req.approve else "denied"}

    return router
