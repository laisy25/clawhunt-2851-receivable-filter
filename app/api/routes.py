"""回款计划列表路由。"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..clock import get_today
from ..db import get_session
from ..enums import INVOICE_STATUS_VALUES, ITEM_STATUS_VALUES
from ..iam.authz import Principal, current_principal
from ..schemas import PaymentPlanListOut
from ..services.payment_plans import DEFAULT_SORT, SORT_KEYS, list_payment_plans, parse_list_params

router = APIRouter(prefix="/api/crm", tags=["crm"])


@router.get(
    "/payment-plans",
    response_model=PaymentPlanListOut,
    summary="回款计划列表（支持逾期天数、本月应收与开票状态汇总）",
)
def list_payment_plans_endpoint(  # noqa: PLR0913 - 查询参数多，逐个声明便于生成 API 文档
    status: list[str] | None = Query(
        None,
        description="收款状态，可重复传或逗号分隔，取值：%s" % ", ".join(ITEM_STATUS_VALUES),
    ),
    invoice_status: list[str] | None = Query(
        None,
        description="开票状态，可重复传或逗号分隔，取值：%s" % ", ".join(INVOICE_STATUS_VALUES),
    ),
    company_id: uuid.UUID | None = Query(None, description="会员企业 id"),
    contract_id: uuid.UUID | None = Query(None, description="合同 id"),
    due_from: date | None = Query(None, description="到期日起（含）"),
    due_to: date | None = Query(None, description="到期日止（含）"),
    due_month: str | None = Query(None, description="到期月份 YYYY-MM，等价于该月首日至末日"),
    overdue_days_min: int | None = Query(None, description="逾期天数下限：今天减到期日大于等于 N，且未结清"),
    outstanding_only: bool = Query(False, description="为真时只返回应收大于实收的期次"),
    amount_min_fen: int | None = Query(None, description="应收金额下限（分，含）"),
    amount_max_fen: int | None = Query(None, description="应收金额上限（分，含）"),
    q: str | None = Query(None, description="合同号前缀或企业名称模糊匹配"),
    sort: str = Query(DEFAULT_SORT, description="排序，白名单：%s" % ", ".join(SORT_KEYS)),
    page: int = Query(1, description="页码，从 1 开始"),
    page_size: int | None = Query(None, description="每页条数，默认 20，最大 100"),
    principal: Principal = Depends(current_principal),
    today: date = Depends(get_today),
    session: Session = Depends(get_session),
) -> PaymentPlanListOut:
    params = parse_list_params(
        org_id=principal.org_id,
        site_id=principal.site_id,
        status=status,
        invoice_status=invoice_status,
        company_id=company_id,
        contract_id=contract_id,
        due_from=due_from,
        due_to=due_to,
        due_month=due_month,
        overdue_days_min=overdue_days_min,
        outstanding_only=outstanding_only,
        amount_min_fen=amount_min_fen,
        amount_max_fen=amount_max_fen,
        q=q,
        sort=sort,
        page=page,
        page_size=page_size,
        today=today,
    )
    return list_payment_plans(session, params)
