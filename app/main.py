"""FastAPI 应用装配。

* 错误信封在这里注册一次（见 :mod:`app.errors`）。
* ``/healthz`` 不碰数据库：容器探活不该因为库慢而被判死；
  真正的库连通性由 ``/readyz`` 探（执行 ``SELECT 1``）。
"""

from __future__ import annotations

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from .api.routes import router
from .db import get_session
from .errors import register_error_handlers

API_TITLE = "会员空间平台 · CRM 回款计划"
API_VERSION = "1.0.0"


def create_app() -> FastAPI:
    application = FastAPI(
        title=API_TITLE,
        version=API_VERSION,
        description="S2-CRM-032 回款计划列表：逾期天数、本月应收与开票状态汇总。",
    )
    register_error_handlers(application)
    application.include_router(router)

    @application.get("/healthz", tags=["ops"], summary="存活探针（不碰数据库）")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/readyz", tags=["ops"], summary="就绪探针（执行 SELECT 1）")
    def readyz(session: Session = Depends(get_session)) -> dict[str, str]:
        session.execute(text("SELECT 1"))
        return {"status": "ready"}

    return application


app = create_app()

__all__ = ["create_app", "app", "API_TITLE", "API_VERSION"]
