"""租户策略引擎解析。

口径（商业规划一致）: **内置策略/因子共享, 用户自定义独享**。

- 内置策略 (app/strategy/builtin/*.py): 代码内置, 所有用户共享。
- 用户自定义策略 (custom/ai/composite): 按 user_id 分目录,
    邮箱账号登录(租户上下文)时只加载该用户的策略目录;
    面板密码会话/后台任务(无租户上下文)回退到全局 data/strategies/* (兼容旧数据)。

实现: 每用户 StrategyEngine 实例缓存于 app.state.tenant_strategy_engines,
保存/删除策略后调用 invalidate_tenant_engine 失效对应实例。
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from fastapi import Request

from app.services import tenant
from app.strategy.engine import StrategyEngine


def _builtin_dir() -> Path:
    import app.strategy.engine as _engine_mod

    return Path(_engine_mod.__file__).resolve().parent / "builtin"


def strategy_dirs_for(data_dir: Path, uid: int | None) -> list[Path]:
    """内置(共享) + 用户自定义目录; uid=None → 全局自定义目录(兼容)。"""
    dirs = [_builtin_dir()]
    if uid is None:
        dirs += [
            data_dir / "strategies" / "custom",
            data_dir / "strategies" / "ai",
            data_dir / "strategies" / "composite",
        ]
    else:
        priv = data_dir / "user_data" / "users" / str(uid)
        dirs += [
            priv / "strategies" / "custom",
            priv / "strategies" / "ai",
            priv / "strategies" / "composite",
        ]
    return dirs


def _build_engine(app, data_dir: Path, uid: int | None) -> StrategyEngine:
    from app.strategy import config as strategy_config

    override_loader: Callable[[str], dict] | None = None
    if uid is None:
        override_loader = lambda sid: strategy_config.load_override(data_dir, sid)
    else:
        priv = data_dir / "user_data" / "users" / str(uid)
        override_loader = lambda sid: strategy_config.load_override(priv, sid)
    return StrategyEngine(
        strategy_dirs=strategy_dirs_for(data_dir, uid),
        override_loader=override_loader,
    )


def get_strategy_engine(request: Request) -> StrategyEngine | None:
    """当前请求视角的策略引擎: 内置共享 + 该用户自定义独享。

    - 租户(邮箱账号登录): 用户专属引擎(懒加载 + 缓存池)。
    - 无租户(面板密码会话 / 后台): 全局引擎(内置 + 全局自定义, 兼容旧数据)。
    """
    app = request.app
    uid = tenant.current_user_id()
    if uid is None:
        return getattr(app.state, "strategy_engine", None)
    pool: dict[int, StrategyEngine] = getattr(app.state, "tenant_strategy_engines", None)
    if pool is None:
        return None
    engine = pool.get(uid)
    if engine is None:
        data_dir = app.state.repo.store.data_dir
        engine = _build_engine(app, data_dir, uid)
        pool[uid] = engine
    return engine


def invalidate_tenant_engine(app, uid: int | None = None) -> None:
    """策略保存/删除后失效用户引擎缓存(下次请求重建)。"""
    if uid is None:
        uid = tenant.current_user_id()
    pool: dict[int, StrategyEngine] | None = getattr(app.state, "tenant_strategy_engines", None)
    if pool is not None and uid is not None:
        pool.pop(uid, None)
