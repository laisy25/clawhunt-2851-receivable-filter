"""引擎 / 会话 / 元数据基类。

* :class:`Base` 带统一约束命名约定，Alembic 生成的约束名与模型一致，
  后续 ``alembic check`` 不会因为命名差异反复报"改个名"。
* 时间一律带时区（UTC），金额一律整数分（BIGINT），绝不出现浮点。
* 引擎按需创建：import 模块不会连库，便于 CI 里先跑静态检查。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone

from sqlalchemy import MetaData, create_engine
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import Settings

#: 统一约束命名（PK/FK/CHECK/INDEX/UNIQUE）
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """全部业务表的公共元数据（Alembic ``target_metadata``）。"""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> uuid.UUID:
    """主键由应用侧生成，便于"先写子表再回填"的批量场景。"""
    return uuid.uuid4()


def build_engine(database_url: str, *, statement_timeout_ms: int | None = None, echo: bool = False) -> Engine:
    """按 URL 建引擎。生产只走 PostgreSQL；``application_name`` 便于排查锁与慢查询。"""
    connect_args: dict[str, object] = {}
    if not database_url.startswith("sqlite"):
        options = "-c application_name=crm_payment_plans"
        if statement_timeout_ms:
            options += " -c statement_timeout=%d" % statement_timeout_ms
        connect_args["options"] = options
    return create_engine(
        database_url,
        future=True,
        echo=echo,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args=connect_args,
    )


def build_session_factory(bind: Engine | Connection) -> sessionmaker[Session]:
    """``bind`` 可以是 Engine，也可以是已开事务的 Connection（单测用后者做整体回滚）。"""
    return sessionmaker(bind=bind, expire_on_commit=False, future=True)


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        settings = Settings.from_env()
        _engine = build_engine(settings.database_url, statement_timeout_ms=settings.statement_timeout_ms)
        _session_factory = build_session_factory(_engine)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def get_session() -> Iterator[Session]:
    """FastAPI 依赖：每请求一个只读会话；异常自动关闭。"""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def reset_engine() -> None:
    """切换 ``DATABASE_URL`` 后重建引擎（脚本与单测用）。"""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
