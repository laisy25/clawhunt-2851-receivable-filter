"""统一错误信封。

所有 4xx 都长这样，前端不用为每个接口写一套解析：

.. code-block:: json

    {"error": {"code": "invalid_sort", "message": "...", "field": "sort",
               "details": {"allowed": ["due_date", "-amount_due_fen"]}}}

``code`` 是稳定标识（前端做分支判断用它，不看中文文案），``field`` 直接对应
出问题的查询参数名，便于把错误定位到表单控件上。
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """业务校验失败：参数非法、身份缺失、排序键不在白名单。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        field: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.field = field
        self.details = details or {}

    def to_response(self) -> JSONResponse:
        return JSONResponse(
            status_code=self.status_code,
            content={
                "error": {
                    "code": self.code,
                    "message": self.message,
                    "field": self.field,
                    "details": self.details,
                }
            },
        )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _handle_api_error(_: Request, exc: ApiError) -> JSONResponse:
        return exc.to_response()

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        """把框架自带校验（类型错误、越界、缺参）也收进同一个信封。"""
        errors = []
        for item in exc.errors():
            loc = [str(part) for part in item.get("loc", ()) if part not in ("query", "path", "body")]
            errors.append(
                {
                    "field": ".".join(loc) or None,
                    "message": item.get("msg", ""),
                    "type": item.get("type", ""),
                }
            )
        first = errors[0] if errors else {"field": None, "message": "请求参数校验失败"}
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "请求参数校验失败",
                    "field": first.get("field"),
                    "details": {"errors": errors},
                }
            },
        )
