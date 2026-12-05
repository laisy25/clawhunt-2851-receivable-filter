"""响应模型：字段名与工单原文一一对应，金额一律整数分。"""

from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class PaymentPlanItemOut(BaseModel):
    """列表项（一期应收）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    contract_id: uuid.UUID
    contract_no: str
    company_id: uuid.UUID
    company_name: str
    installment_no: int
    due_date: date
    amount_due_fen: int
    amount_received_fen: int
    #: 应收减实收；库层 CHECK 保证非负
    outstanding_fen: int
    #: 未结清且已过到期日的天数，否则 0（相对"今天"，由依赖注入，可冻结）
    overdue_days: int
    #: 库中值，不在查询时重新派生
    status: str
    invoice_status: str
    invoice_no: str | None


class SummaryOut(BaseModel):
    """汇总口径与筛选一致、不受分页影响。"""

    amount_due_total_fen: int
    amount_received_total_fen: int
    outstanding_total_fen: int
    #: 按库中 status 计数（只列出现过的值）
    by_status: dict[str, int] = Field(default_factory=dict)
    #: 按库中 invoice_status 计数
    by_invoice_status: dict[str, int] = Field(default_factory=dict)


class AppliedFilters(BaseModel):
    """回显实际生效的筛选条件，财务对账留痕、排查"为什么少了一条"用。"""

    status: list[str] = Field(default_factory=list)
    invoice_status: list[str] = Field(default_factory=list)
    company_id: uuid.UUID | None = None
    contract_id: uuid.UUID | None = None
    due_from: date | None = None
    due_to: date | None = None
    due_month: str | None = None
    overdue_days_min: int | None = None
    outstanding_only: bool = False
    amount_min_fen: int | None = None
    amount_max_fen: int | None = None
    q: str | None = None
    sort: str
    today: date
    site_id: uuid.UUID | None = None


class PaymentPlanListOut(BaseModel):
    items: list[PaymentPlanItemOut]
    page: int
    page_size: int
    total: int
    summary: SummaryOut
    applied_filters: AppliedFilters


__all__ = [
    "PaymentPlanItemOut",
    "SummaryOut",
    "AppliedFilters",
    "PaymentPlanListOut",
]
