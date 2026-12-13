"""AI 助手用户级持久化 — 会话/消息/记忆/审计。

设计:
- 与 user_store 一样使用 SQLite；库文件放在 ``data/user_data/assistant.db``。
- 所有读写都以 ``user_id`` 为第一过滤条件，服务层不提供跨用户查询入口。
- 会话以 payload JSON 保留前端完整结构（含工具足迹/确认卡/图表），
  同时把 user/assistant 文本拆到 messages 表，便于后续检索与统计。
- 记忆与审计表先落库，P0 不暴露记忆 UI；后续能力直接复用。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.config import settings

_LOCK = threading.RLock()
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_SESSIONS = 20
_MAX_MESSAGES = 200
_MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
_MAX_CONTENT = 20_000
_SCHEMA_READY = False
logger = logging.getLogger(__name__)


def _db_path() -> Path:
    p = settings.data_dir / "user_data" / "assistant.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_schema() -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _LOCK:
        if _SCHEMA_READY:
            return
        _init_schema()
        _SCHEMA_READY = True


def _init_schema() -> None:
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                archived INTEGER NOT NULL DEFAULT 0,
                payload TEXT NOT NULL,
                PRIMARY KEY (user_id, id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_user_updated "
            "ON sessions(user_id, updated_at DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                tool_meta TEXT,
                created_at REAL NOT NULL,
                PRIMARY KEY (user_id, id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_user_session "
            "ON messages(user_id, session_id, created_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                confidence REAL NOT NULL DEFAULT 0.5,
                source TEXT NOT NULL DEFAULT '',
                expires_at REAL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(user_id, key)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                session_id TEXT,
                tool TEXT NOT NULL,
                args_hash TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                elapsed_ms INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_audit_user_created "
            "ON audit(user_id, created_at DESC)"
        )


def user_id_of(user: dict[str, Any] | None) -> int:
    """当前用户 id；旧面板密码会话没有账号，统一落 0（单用户兼容）。"""
    if not user:
        return 0
    try:
        return int(user.get("id") or 0)
    except (TypeError, ValueError):
        return 0


def _clean_text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _normalize_session(payload: dict[str, Any]) -> dict[str, Any]:
    session_id = _clean_text(payload.get("id"), 64)
    if not _SESSION_ID_RE.match(session_id):
        raise ValueError("会话 id 非法")
    messages = payload.get("messages") or []
    if not isinstance(messages, list):
        raise ValueError("messages 必须是数组")
    if len(messages) > _MAX_MESSAGES:
        messages = messages[-_MAX_MESSAGES:]
    now = time.time() * 1000
    created = payload.get("createdAt")
    updated = payload.get("updatedAt")
    return {
        "id": session_id,
        "title": _clean_text(payload.get("title") or "新对话", 80),
        "createdAt": float(created) if isinstance(created, (int, float)) else now,
        "updatedAt": float(updated) if isinstance(updated, (int, float)) else now,
        "messages": messages,
    }


def save_session(user: dict[str, Any] | None, payload: dict[str, Any]) -> dict[str, Any]:
    """按 user_id upsert 一个会话；payload 是前端完整会话结构。"""
    _ensure_schema()
    session = _normalize_session(payload)
    uid = user_id_of(user)
    raw = json.dumps(session, ensure_ascii=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
        raise ValueError("会话内容过大，请开启新对话")
    now = time.time() * 1000
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO sessions (id, user_id, title, created_at, updated_at, archived, payload)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            ON CONFLICT(user_id, id) DO UPDATE SET
                title=excluded.title,
                created_at=excluded.created_at,
                updated_at=excluded.updated_at,
                payload=excluded.payload
            """,
            (session["id"], uid, session["title"], session["createdAt"], now, raw),
        )
        # 文本消息拆分：只存 user/assistant，工具足迹不进消息表（payload 已保留）
        conn.execute("DELETE FROM messages WHERE user_id=? AND session_id=?", (uid, session["id"]))
        for idx, message in enumerate(session["messages"]):
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "")
            if role not in {"user", "assistant"}:
                continue
            content = _clean_text(message.get("content"), _MAX_CONTENT)
            if not content:
                continue
            msg_id = f"{session['id']}:{idx}"
            conn.execute(
                "INSERT INTO messages (id, user_id, session_id, role, content, tool_meta, created_at) "
                "VALUES (?, ?, ?, ?, ?, NULL, ?)",
                (msg_id, uid, session["id"], role, content, now),
            )
        # 每个账号只保留最近 N 个会话，避免服务端无限增长；列表与前端上限一致。
        stale = conn.execute(
            "SELECT id FROM sessions WHERE user_id=? AND archived=0 "
            "ORDER BY updated_at DESC, created_at DESC LIMIT -1 OFFSET ?",
            (uid, _MAX_SESSIONS),
        ).fetchall()
        for row in stale:
            stale_id = row["id"]
            conn.execute("DELETE FROM sessions WHERE user_id=? AND id=?", (uid, stale_id))
            conn.execute("DELETE FROM messages WHERE user_id=? AND session_id=?", (uid, stale_id))
    return session


def list_sessions(user: dict[str, Any] | None, limit: int = _MAX_SESSIONS) -> list[dict[str, Any]]:
    _ensure_schema()
    uid = user_id_of(user)
    limit = max(1, min(int(limit or _MAX_SESSIONS), _MAX_SESSIONS))
    with _LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT payload FROM sessions WHERE user_id=? AND archived=0 "
            "ORDER BY updated_at DESC LIMIT ?",
            (uid, limit),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row["payload"])
        except Exception:
            continue
        if isinstance(payload, dict) and payload.get("id"):
            out.append(payload)
    return out


def get_session(user: dict[str, Any] | None, session_id: str) -> dict[str, Any] | None:
    if not _SESSION_ID_RE.match(_clean_text(session_id, 64)):
        return None
    _ensure_schema()
    uid = user_id_of(user)
    with _LOCK, _connect() as conn:
        row = conn.execute(
            "SELECT payload FROM sessions WHERE user_id=? AND id=?",
            (uid, session_id),
        ).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload"])
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def delete_session(user: dict[str, Any] | None, session_id: str) -> bool:
    if not _SESSION_ID_RE.match(_clean_text(session_id, 64)):
        return False
    _ensure_schema()
    uid = user_id_of(user)
    with _LOCK, _connect() as conn:
        row = conn.execute(
            "DELETE FROM sessions WHERE user_id=? AND id=?", (uid, session_id)
        )
        conn.execute(
            "DELETE FROM messages WHERE user_id=? AND session_id=?", (uid, session_id)
        )
        return row.rowcount > 0


def set_memory(
    user: dict[str, Any] | None,
    *,
    key: str,
    value: Any,
    kind: str = "explicit",
    confidence: float = 0.8,
    source: str = "",
    expires_at: float | None = None,
) -> dict[str, Any]:
    _ensure_schema()
    uid = user_id_of(user)
    clean_key = _clean_text(key, 80).strip()
    if not clean_key:
        raise ValueError("记忆 key 不能为空")
    now = time.time() * 1000
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO memory (user_id, kind, key, value, confidence, source, expires_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, key) DO UPDATE SET
                kind=excluded.kind, value=excluded.value, confidence=excluded.confidence,
                source=excluded.source, expires_at=excluded.expires_at, updated_at=excluded.updated_at
            """,
            (uid, _clean_text(kind, 16), clean_key, _clean_text(value, 2000),
             float(confidence), _clean_text(source, 200), expires_at, now, now),
        )
    return {"key": clean_key, "value": value, "kind": kind}


def list_memory(user: dict[str, Any] | None) -> list[dict[str, Any]]:
    _ensure_schema()
    uid = user_id_of(user)
    now = time.time() * 1000
    with _LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT kind, key, value, confidence, source, expires_at, updated_at "
            "FROM memory WHERE user_id=? AND (expires_at IS NULL OR expires_at > ?) "
            "ORDER BY updated_at DESC",
            (uid, now),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_memory(user: dict[str, Any] | None, key: str) -> bool:
    _ensure_schema()
    uid = user_id_of(user)
    with _LOCK, _connect() as conn:
        row = conn.execute("DELETE FROM memory WHERE user_id=? AND key=?", (uid, key))
        return row.rowcount > 0


def log_tool(
    user: dict[str, Any] | None,
    *,
    tool: str,
    args: dict[str, Any] | None,
    status: str,
    elapsed_ms: int = 0,
    session_id: str = "",
) -> None:
    """审计工具执行；只存参数摘要哈希，不落原始参数。"""
    try:
        _ensure_schema()
        uid = user_id_of(user)
        raw = json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        with _LOCK, _connect() as conn:
            conn.execute(
                "INSERT INTO audit (user_id, session_id, tool, args_hash, status, elapsed_ms, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (uid, _clean_text(session_id, 64) or None, _clean_text(tool, 80), digest,
                 _clean_text(status, 16), max(0, int(elapsed_ms)), time.time() * 1000),
            )
    except Exception:
        # 审计失败不能影响主流程；记录日志便于排查磁盘/权限问题
        logger.warning("assistant audit write failed", exc_info=True)


def list_audit(user: dict[str, Any] | None, limit: int = 50) -> list[dict[str, Any]]:
    _ensure_schema()
    uid = user_id_of(user)
    limit = max(1, min(int(limit or 50), 200))
    with _LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT session_id, tool, args_hash, status, elapsed_ms, created_at "
            "FROM audit WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (uid, limit),
        ).fetchall()
    return [dict(r) for r in rows]

