"""枚举字典：数据库 CHECK、Pydantic 校验、接口文档共用同一份字面量。

为什么不用 PG 原生 ENUM：增删值要 ``ALTER TYPE``，且 Alembic downgrade
时类型残留很脏；两周一迭代的节奏下 ``VARCHAR + CHECK`` 更稳。
"""

from __future__ import annotations

from enum import Enum


class PlanStatus(str, Enum):
    """计划状态。draft 草稿可改，active 生效，superseded 被新版本取代，closed 结清。"""

    DRAFT = "draft"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    CLOSED = "closed"


class ItemStatus(str, Enum):
    """期次收款状态（库里存什么，接口就返回什么，查询时不重新派生）。"""

    PENDING = "pending"
    PARTIALLY_RECEIVED = "partially_received"
    RECEIVED = "received"
    OVERDUE = "overdue"
    WAIVED = "waived"
    CANCELLED = "cancelled"


class InvoiceStatus(str, Enum):
    """开票状态。"""

    NOT_INVOICED = "not_invoiced"
    INVOICING = "invoicing"
    INVOICED = "invoiced"
    RED_FLUSHED = "red_flushed"


def values(enum_cls: type[Enum]) -> tuple[str, ...]:
    """按声明顺序取字面量（CHECK 也按这个顺序写，便于比对）。"""
    return tuple(member.value for member in enum_cls)


PLAN_STATUS_VALUES = values(PlanStatus)
ITEM_STATUS_VALUES = values(ItemStatus)
INVOICE_STATUS_VALUES = values(InvoiceStatus)

#: 不计入逾期的状态：减免/作废的期次即使过了到期日也不再催收
NOT_OVERDUE_STATUSES = (ItemStatus.WAIVED.value, ItemStatus.CANCELLED.value)


def sql_in_list(allowed: tuple[str, ...]) -> str:
    """生成 CHECK 用的 ``('a', 'b')`` 片段。"""
    return "(" + ", ".join("'%s'" % v for v in allowed) + ")"


__all__ = [
    "PlanStatus",
    "ItemStatus",
    "InvoiceStatus",
    "PLAN_STATUS_VALUES",
    "ITEM_STATUS_VALUES",
    "INVOICE_STATUS_VALUES",
    "NOT_OVERDUE_STATUSES",
    "sql_in_list",
]
