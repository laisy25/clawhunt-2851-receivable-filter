"""S2-IAM 未合入前的身份与数据范围接口桩。

生产形态：网关校验 token 后注入 ``X-User-Id`` / ``X-Org-Id`` / ``X-Permissions``，
S2-IAM 再按角色下发数据范围（站点、业务员归属）。本单先把同一组请求头当作
事实来源，替换点集中在 :func:`current_principal` 一处，接 S2-IAM 时只改这里。

数据范围规则
------------
* ``org_id`` 必填：所有查询自动按它过滤，缺了直接 403，绝不回退到"全部租户"。
* ``site_id`` 可选：带上就再按站点收窄（IAM 的数据范围维度之一）。
* 本接口只读，不校验写权限；读权限由网关按 ``crm.payment_plan.read`` 放行。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Header

from ..errors import ApiError

#: 权限码（与 S2-IAM 权限字典一致，供网关与后续工单复用）
CRM_PAYMENT_PLAN_READ = "crm.payment_plan.read"


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID | None = None
    permissions: frozenset[str] = frozenset()

    def has(self, permission: str) -> bool:
        return permission in self.permissions or "*" in self.permissions


def _parse_uuid(raw: str, *, header: str, code: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ApiError(
            403, code, "缺少或非法的调用方身份", field=header
        ) from exc


async def current_principal(
    x_user_id: str = Header(default="", alias="X-User-Id"),
    x_org_id: str = Header(default="", alias="X-Org-Id"),
    x_site_id: str = Header(default="", alias="X-Site-Id"),
    x_permissions: str = Header(default="", alias="X-Permissions"),
) -> Principal:
    """从请求头解析调用方身份（S2-IAM 对接点，见 README）。"""
    if not x_user_id.strip():
        raise ApiError(403, "unauthenticated", "缺少调用方身份", field="X-User-Id")
    user_id = _parse_uuid(x_user_id.strip(), header="X-User-Id", code="unauthenticated")
    if not x_org_id.strip():
        raise ApiError(403, "missing_org_scope", "缺少组织数据范围", field="X-Org-Id")
    org_id = _parse_uuid(x_org_id.strip(), header="X-Org-Id", code="missing_org_scope")
    site_id = None
    if x_site_id.strip():
        site_id = _parse_uuid(x_site_id.strip(), header="X-Site-Id", code="invalid_site_scope")
    permissions = frozenset(p.strip() for p in x_permissions.split(",") if p.strip())
    return Principal(user_id=user_id, org_id=org_id, site_id=site_id, permissions=permissions)


__all__ = ["Principal", "current_principal", "CRM_PAYMENT_PLAN_READ"]
