"""P0 助手用户隔离：会话/记忆/审计按 user_id 分区 + 能力包过滤 + HTTP 接口。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.custom.assistant import roles as assistant_roles
from app.custom.assistant import store as assistant_store
from app.custom.assistant import tools as assistant_tools
from app.extensions.loader import configure_backend_extensions


def _user(uid: int, role: str = "free") -> dict[str, Any]:
    return {
        "id": uid,
        "role": role,
        "is_active": True,
        "subscription_expires_at": None,
    }


def _session(sid: str, text: str = "hi") -> dict[str, Any]:
    return {
        "id": sid,
        "title": text,
        "createdAt": 1000,
        "updatedAt": 1000,
        "messages": [
            {"id": "u1", "role": "user", "content": text, "ts": 1000},
            {"id": "a1", "role": "assistant", "content": "hello", "ts": 1001},
        ],
    }


@pytest.fixture()
def store_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = tmp_path / "assistant.db"
    monkeypatch.setattr(assistant_store, "_db_path", lambda: db)
    monkeypatch.setattr(assistant_store, "_SCHEMA_READY", False)
    yield db
    monkeypatch.setattr(assistant_store, "_SCHEMA_READY", False)


def test_sessions_are_partitioned_by_user(store_db: Path) -> None:
    a, b = _user(101), _user(202)
    assistant_store.save_session(a, _session("a1", "A 的对话"))
    assistant_store.save_session(b, _session("b1", "B 的对话"))

    assert [s["id"] for s in assistant_store.list_sessions(a)] == ["a1"]
    assert [s["id"] for s in assistant_store.list_sessions(b)] == ["b1"]
    assert assistant_store.get_session(a, "b1") is None
    assert assistant_store.delete_session(b, "a1") is False
    assert assistant_store.delete_session(a, "a1") is True
    assert assistant_store.list_sessions(a) == []


def test_messages_and_audit_are_partitioned(store_db: Path) -> None:
    a, b = _user(101), _user(202)
    assistant_store.save_session(a, _session("a1"),)
    assistant_store.save_session(b, _session("b1"))

    with assistant_store._connect() as conn:
        a_msgs = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE user_id=?", (101,)
        ).fetchone()[0]
        b_msgs = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE user_id=?", (202,)
        ).fetchone()[0]
    assert a_msgs == 2 and b_msgs == 2

    assistant_store.log_tool(a, tool="get_stock_quote", args={"symbol": "600519"}, status="ok", elapsed_ms=12, session_id="a1")
    assistant_store.log_tool(b, tool="run_backtest", args={"strategy": "demo"}, status="error", elapsed_ms=30, session_id="b1")
    a_audit = assistant_store.list_audit(a)
    b_audit = assistant_store.list_audit(b)
    assert [r["tool"] for r in a_audit] == ["get_stock_quote"]
    assert [r["tool"] for r in b_audit] == ["run_backtest"]
    # 审计只存参数摘要，不能落原始参数
    assert "600519" not in str(a_audit)


def test_sessions_are_pruned_to_recent_limit(store_db: Path) -> None:
    a = _user(101)
    for idx in range(assistant_store._MAX_SESSIONS + 1):
        assistant_store.save_session(a, _session(f"s{idx}", f"第 {idx} 个会话"))
    kept = assistant_store.list_sessions(a)
    assert len(kept) == assistant_store._MAX_SESSIONS
    assert kept[0]["id"] == f"s{assistant_store._MAX_SESSIONS}"
    assert assistant_store.get_session(a, "s0") is None


def test_memory_is_partitioned(store_db: Path) -> None:
    a, b = _user(101), _user(202)
    assistant_store.set_memory(a, key="risk_pref", value="保守")
    assert [m["key"] for m in assistant_store.list_memory(a)] == ["risk_pref"]
    assert assistant_store.list_memory(b) == []
    assert assistant_store.delete_memory(b, "risk_pref") is False
    assert assistant_store.delete_memory(a, "risk_pref") is True


def test_capability_matrix_filters_schemas_and_execution() -> None:
    free, pro, admin = _user(1, "free"), _user(2, "pro"), _user(3, "admin")
    schemas = [
        {"type": "function", "function": {"name": n}} for n in (
            "get_stock_quote", "run_backtest", "add_to_watchlist",
            "create_signal_strategy", "sync_data", "not_registered_yet",
        )
    ]

    def names(user):
        return {s["function"]["name"] for s in assistant_roles.filter_tool_schemas(schemas, user)}

    assert names(free) == {"get_stock_quote", "run_backtest"}
    assert names(pro) == {"get_stock_quote", "run_backtest", "add_to_watchlist", "create_signal_strategy"}
    assert names(admin) == {s["function"]["name"] for s in schemas}
    assert assistant_roles.check_tool_allowed("add_to_watchlist", free)[0] is False
    assert assistant_roles.check_tool_allowed("add_to_watchlist", pro)[0] is True
    assert assistant_roles.check_tool_allowed("sync_data", pro)[0] is False
    assert assistant_roles.check_tool_allowed("sync_data", admin)[0] is True
    # 未登记的新工具 fail-closed：免费/专业都不可见，管理员可见
    assert assistant_roles.check_tool_allowed("not_registered_yet", pro)[0] is False


def test_all_shipped_tools_are_registered_in_capability_matrix() -> None:
    names = {
        str(s.get("function", {}).get("name") or "")
        for s in assistant_tools.build_tool_schemas()
    }
    assert names
    assert names <= set(assistant_roles.TOOL_CAPABILITIES)


def test_sessions_http_api_isolated_by_request_user(store_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()

    @app.middleware("http")
    async def inject_user(request, call_next):
        uid = request.headers.get("x-test-user")
        if uid:
            request.state.user = _user(int(uid))
        return await call_next(request)

    configure_backend_extensions(app)
    client = TestClient(app)
    a = {"x-test-user": "101"}
    b = {"x-test-user": "202"}

    put = client.put("/api/custom/assistant/sessions/a1", json=_session("a1", "A"), headers=a)
    assert put.status_code == 200, put.text
    assert client.get("/api/custom/assistant/sessions", headers=a).json()["sessions"][0]["id"] == "a1"
    assert client.get("/api/custom/assistant/sessions", headers=b).json()["sessions"] == []
    assert client.get("/api/custom/assistant/sessions/a1", headers=b).status_code == 404
    assert client.delete("/api/custom/assistant/sessions/a1", headers=b).status_code == 404
    assert client.delete("/api/custom/assistant/sessions/a1", headers=a).status_code == 200
