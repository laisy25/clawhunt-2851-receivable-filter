"""GET /api/crm/payment-plans 的查询实现：参数校验、筛选、排序、分页、汇总。

结构
----
1. :func:`parse_list_params` 把原始查询参数校验成不可变 :class:`ListParams`，
   所有"坏输入"都在这里变成 4xx（错误枚举见 README）。
2. :func:`build_filtered_subquery` 只写一次 WHERE：租户、软删除、已合并、
   各筛选项。列表、计数、汇总全部从这一个子查询出发，
   所以"汇总三个合计 == 逐条相加"是结构保证，而不是靠两处逻辑碰巧一致。
3. :func:`list_payment_plans` 执行 4 条查询（列表 / 合计与条数 / 按状态 / 按开票状态），
   分页只影响第 1 条。
"""

from __future__ import annotations

import calendar
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Sequence

from sqlalchemy import BigInteger, Date, Integer, and_, cast, case, func, literal, or_, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..enums import (
    INVOICE_STATUS_VALUES,
    ITEM_STATUS_VALUES,
    NOT_OVERDUE_STATUSES,
)
from ..errors import ApiError
from ..models import Company, Contract, PaymentPlan, PaymentPlanItem
from ..schemas import AppliedFilters, PaymentPlanItemOut, PaymentPlanListOut, SummaryOut

#: 排序白名单：只允许这 4 个值，其余一律 422（SQL 拼接永不接触用户输入）
SORT_KEYS: tuple[str, ...] = ("due_date", "-amount_due_fen", "-overdue_days", "contract_no")
DEFAULT_SORT = "due_date"

_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_PAGE_MAX = 100_000
_OVERDUE_DAYS_MAX = 3_650
#: 金额列是 BIGINT：超出这个范围的值必须在参数层拦下，
#: 否则会一路绑到 SQL 上变成 ``bigint out of range``（500 而不是 422）。
_AMOUNT_FEN_MAX = 9_223_372_036_854_775_807
_Q_MAX_LEN = 64
_LIKE_ESCAPE = "\\"


# --------------------------------------------------------------------------- #
# 参数校验
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ListParams:
    org_id: uuid.UUID
    site_id: uuid.UUID | None
    statuses: tuple[str, ...]
    invoice_statuses: tuple[str, ...]
    company_id: uuid.UUID | None
    contract_id: uuid.UUID | None
    due_from: date | None
    due_to: date | None
    due_month: str | None
    month_range: tuple[date, date] | None
    overdue_days_min: int | None
    outstanding_only: bool
    amount_min_fen: int | None
    amount_max_fen: int | None
    q: str | None
    sort: str
    page: int
    page_size: int
    today: date
    raw: dict[str, Any] = field(default_factory=dict)

    def applied(self) -> AppliedFilters:
        return AppliedFilters(
            status=list(self.statuses),
            invoice_status=list(self.invoice_statuses),
            company_id=self.company_id,
            contract_id=self.contract_id,
            due_from=self.due_from,
            due_to=self.due_to,
            due_month=self.due_month,
            overdue_days_min=self.overdue_days_min,
            outstanding_only=self.outstanding_only,
            amount_min_fen=self.amount_min_fen,
            amount_max_fen=self.amount_max_fen,
            q=self.q,
            sort=self.sort,
            today=self.today,
            site_id=self.site_id,
        )


def _split_multi(values: Sequence[str] | None) -> list[str]:
    """支持 ``?status=pending&status=overdue`` 与 ``?status=pending,overdue`` 两种写法。"""
    out: list[str] = []
    for value in values or ():
        for part in str(value).split(","):
            item = part.strip()
            if item and item not in out:
                out.append(item)
    return out


def _validate_multi(
    raw_values: Sequence[str] | None, allowed: tuple[str, ...], field_name: str
) -> tuple[str, ...]:
    chosen = _split_multi(raw_values)
    unknown = [v for v in chosen if v not in allowed]
    if unknown:
        raise ApiError(
            422,
            "invalid_" + field_name,
            "%s 取值不在允许范围" % field_name,
            field=field_name,
            details={"invalid": unknown, "allowed": list(allowed)},
        )
    return tuple(chosen)


def parse_month(raw: str) -> tuple[date, date]:
    """``YYYY-MM`` → 该月首日与末日（含）。2 月按实际天数，闰年 29 天。"""
    match = _MONTH_RE.fullmatch(raw.strip())
    if not match:
        raise ApiError(422, "invalid_due_month", "due_month 需为 YYYY-MM 格式", field="due_month")
    year, month = int(match.group(1)), int(match.group(2))
    if not (2000 <= year <= 2100) or not (1 <= month <= 12):
        raise ApiError(422, "invalid_due_month", "due_month 年份或月份超出范围", field="due_month")
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def escape_like(raw: str) -> str:
    """转义 LIKE 元字符，避免用户输入 ``%`` / ``_`` 变成通配符。"""
    return raw.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2).replace("%", "\\%").replace("_", "\\_")


def _positive_int(raw: int | None, *, field_name: str, maximum: int | None = None) -> int | None:
    if raw is None:
        return None
    if raw < 0:
        raise ApiError(422, "invalid_" + field_name, "%s 不能为负数" % field_name, field=field_name)
    if maximum is not None and raw > maximum:
        raise ApiError(
            422,
            "invalid_" + field_name,
            "%s 不能大于 %d" % (field_name, maximum),
            field=field_name,
            details={"max": maximum},
        )
    return raw


def parse_list_params(
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID | None,
    status: Sequence[str] | None = None,
    invoice_status: Sequence[str] | None = None,
    company_id: uuid.UUID | None = None,
    contract_id: uuid.UUID | None = None,
    due_from: date | None = None,
    due_to: date | None = None,
    due_month: str | None = None,
    overdue_days_min: int | None = None,
    outstanding_only: bool = False,
    amount_min_fen: int | None = None,
    amount_max_fen: int | None = None,
    q: str | None = None,
    sort: str = DEFAULT_SORT,
    page: int = 1,
    page_size: int | None = None,
    today: date,
    settings: Settings | None = None,
) -> ListParams:
    cfg = settings or Settings.from_env()

    if sort not in SORT_KEYS:
        raise ApiError(
            422,
            "invalid_sort",
            "sort 必须取自排序白名单",
            field="sort",
            details={"allowed": list(SORT_KEYS), "default": DEFAULT_SORT},
        )

    if page < 1:
        raise ApiError(422, "invalid_page", "page 从 1 开始", field="page")
    if page > _PAGE_MAX:
        raise ApiError(
            422,
            "invalid_page",
            "page 超出可翻页深度，请收窄筛选条件或用游标分页",
            field="page",
            details={"max": _PAGE_MAX},
        )

    resolved_size = cfg.page_size_default if page_size is None else page_size
    if resolved_size < 1 or resolved_size > cfg.page_size_max:
        raise ApiError(
            422,
            "invalid_page_size",
            "page_size 必须在 1 到 %d 之间" % cfg.page_size_max,
            field="page_size",
            details={"min": 1, "max": cfg.page_size_max, "default": cfg.page_size_default},
        )

    if due_from and due_to and due_from > due_to:
        raise ApiError(
            422,
            "invalid_due_range",
            "due_from 不能晚于 due_to",
            field="due_from",
            details={"due_from": due_from.isoformat(), "due_to": due_to.isoformat()},
        )

    month_range = None
    month_raw = (due_month or "").strip() or None
    if month_raw is not None:
        month_range = parse_month(month_raw)

    amount_min_fen = _positive_int(
        amount_min_fen, field_name="amount_min_fen", maximum=_AMOUNT_FEN_MAX
    )
    amount_max_fen = _positive_int(
        amount_max_fen, field_name="amount_max_fen", maximum=_AMOUNT_FEN_MAX
    )
    if amount_min_fen is not None and amount_max_fen is not None and amount_min_fen > amount_max_fen:
        raise ApiError(
            422,
            "invalid_amount_range",
            "amount_min_fen 不能大于 amount_max_fen",
            field="amount_min_fen",
        )

    overdue_days_min = _positive_int(
        overdue_days_min, field_name="overdue_days_min", maximum=_OVERDUE_DAYS_MAX
    )

    keyword = (q or "").strip()
    if keyword:
        # PostgreSQL 的 text 不允许 NUL；放过去会在驱动层抛异常变成 500。
        # 这类输入必须在参数层就挡成 422（前端只认 error.code）。
        if "\x00" in keyword:
            raise ApiError(
                422,
                "invalid_q",
                "q 不能包含 NUL 字符",
                field="q",
                details={"forbidden": "U+0000"},
            )
        if len(keyword) > _Q_MAX_LEN:
            raise ApiError(
                422,
                "invalid_q",
                "q 长度不能超过 %d" % _Q_MAX_LEN,
                field="q",
                details={"max": _Q_MAX_LEN},
            )
    else:
        keyword = ""

    return ListParams(
        org_id=org_id,
        site_id=site_id,
        statuses=_validate_multi(status, ITEM_STATUS_VALUES, "status"),
        invoice_statuses=_validate_multi(invoice_status, INVOICE_STATUS_VALUES, "invoice_status"),
        company_id=company_id,
        contract_id=contract_id,
        due_from=due_from,
        due_to=due_to,
        due_month=month_raw,
        month_range=month_range,
        overdue_days_min=overdue_days_min,
        outstanding_only=bool(outstanding_only),
        amount_min_fen=amount_min_fen,
        amount_max_fen=amount_max_fen,
        q=keyword or None,
        sort=sort,
        page=page,
        page_size=resolved_size,
        today=today,
    )


# --------------------------------------------------------------------------- #
# 查询构建
# --------------------------------------------------------------------------- #
def overdue_days_python(
    *,
    due_date: date,
    amount_due_fen: int,
    amount_received_fen: int,
    status: str,
    today: date,
) -> int:
    """``overdue_days`` 的 Python 参考实现，与 :func:`overdue_days_expression` 逐字对应。

    写成纯函数是为了让"SQL 算出来的值"和"Python 按需求文字算出来的值"能在同一张表上
    逐行比对（``tests/test_timezone.py::test_sql_overdue_days_matches_python_reference``）。
    """
    unsettled = amount_received_fen < amount_due_fen and status not in NOT_OVERDUE_STATUSES
    if unsettled and due_date < today:
        return (today - due_date).days
    return 0


def overdue_days_expression(today: date):
    """``未结清且已过到期日 → 今天减到期日，否则 0``。

    未结清 = 实收 < 应收 且 状态不属于减免/作废；用同一个"今天"字面量，
    列表展示与筛选判定不会各算各的。
    """
    today_literal = literal(today, Date())
    unsettled = and_(
        PaymentPlanItem.amount_received_fen < PaymentPlanItem.amount_due_fen,
        PaymentPlanItem.status.notin_(NOT_OVERDUE_STATUSES),
    )
    return case(
        (
            and_(unsettled, PaymentPlanItem.due_date < today_literal),
            cast(today_literal - PaymentPlanItem.due_date, Integer),
        ),
        else_=literal(0),
    )


def build_filtered_subquery(params: ListParams):
    """共同 WHERE 的唯一出处：租户、软删除、已合并、全部筛选项。"""
    overdue = overdue_days_expression(params.today)

    conditions = [
        PaymentPlanItem.org_id == params.org_id,
        PaymentPlanItem.deleted_at.is_(None),
        PaymentPlan.deleted_at.is_(None),
        Contract.deleted_at.is_(None),
        Company.deleted_at.is_(None),
        # 已合并到主企业的行不再作为独立主体出现在财务视图
        Company.merged_into_id.is_(None),
    ]
    if params.site_id is not None:
        conditions.append(PaymentPlanItem.site_id == params.site_id)
    if params.statuses:
        conditions.append(PaymentPlanItem.status.in_(params.statuses))
    if params.invoice_statuses:
        conditions.append(PaymentPlanItem.invoice_status.in_(params.invoice_statuses))
    if params.company_id is not None:
        conditions.append(Contract.company_id == params.company_id)
    if params.contract_id is not None:
        conditions.append(Contract.id == params.contract_id)
    if params.due_from is not None:
        conditions.append(PaymentPlanItem.due_date >= params.due_from)
    if params.due_to is not None:
        conditions.append(PaymentPlanItem.due_date <= params.due_to)
    if params.month_range is not None:
        first, last = params.month_range
        conditions.append(PaymentPlanItem.due_date >= first)
        conditions.append(PaymentPlanItem.due_date <= last)
    if params.overdue_days_min is not None:
        # 今天减 due_date >= N ⇔ due_date <= 今天 - N；再叠加"未结清"
        threshold = params.today - timedelta(days=params.overdue_days_min)
        conditions.append(PaymentPlanItem.due_date <= threshold)
        conditions.append(PaymentPlanItem.amount_received_fen < PaymentPlanItem.amount_due_fen)
        conditions.append(PaymentPlanItem.status.notin_(NOT_OVERDUE_STATUSES))
    if params.outstanding_only:
        conditions.append(PaymentPlanItem.amount_received_fen < PaymentPlanItem.amount_due_fen)
    if params.amount_min_fen is not None:
        conditions.append(PaymentPlanItem.amount_due_fen >= params.amount_min_fen)
    if params.amount_max_fen is not None:
        conditions.append(PaymentPlanItem.amount_due_fen <= params.amount_max_fen)
    if params.q:
        conditions.append(_keyword_condition(params.q))

    statement = (
        select(
            PaymentPlanItem.id.label("id"),
            Contract.id.label("contract_id"),
            Contract.contract_no.label("contract_no"),
            Company.id.label("company_id"),
            Company.name.label("company_name"),
            PaymentPlanItem.installment_no.label("installment_no"),
            PaymentPlanItem.due_date.label("due_date"),
            PaymentPlanItem.amount_due_fen.label("amount_due_fen"),
            PaymentPlanItem.amount_received_fen.label("amount_received_fen"),
            (
                PaymentPlanItem.amount_due_fen - PaymentPlanItem.amount_received_fen
            ).label("outstanding_fen"),
            overdue.label("overdue_days"),
            PaymentPlanItem.status.label("status"),
            PaymentPlanItem.invoice_status.label("invoice_status"),
            PaymentPlanItem.invoice_no.label("invoice_no"),
        )
        .select_from(PaymentPlanItem)
        .join(PaymentPlan, PaymentPlan.id == PaymentPlanItem.plan_id)
        .join(Contract, Contract.id == PaymentPlan.contract_id)
        .join(Company, Company.id == Contract.company_id)
        .where(*conditions)
    )
    return statement.subquery("filtered_payment_plans")


def _keyword_condition(keyword: str):
    """``q``：合同号前缀（不区分大小写）或企业名称模糊（pg_trgm 加速）。"""
    escaped = escape_like(keyword)
    prefix = escape_like(keyword.upper()) + "%"
    contains = "%" + escaped + "%"
    return or_(
        # 合同号在库层约定大写，这里把输入转大写后走 text_pattern_ops 索引
        Contract.contract_no.like(prefix, escape=_LIKE_ESCAPE),
        Company.name.ilike(contains, escape=_LIKE_ESCAPE),
    )


def order_expressions(subquery, sort: str) -> tuple:
    """排序白名单 → 固定的 ORDER BY；都补期次号与 id 兜底，翻页不跳行。"""
    columns = {
        "due_date": (subquery.c.due_date.asc(), subquery.c.contract_no.asc()),
        "-amount_due_fen": (subquery.c.amount_due_fen.desc(), subquery.c.due_date.asc()),
        "-overdue_days": (subquery.c.overdue_days.desc(), subquery.c.due_date.asc()),
        "contract_no": (subquery.c.contract_no.asc(), subquery.c.due_date.asc()),
    }
    return (*columns[sort], subquery.c.installment_no.asc(), subquery.c.id.asc())


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #
def list_payment_plans(session: Session, params: ListParams) -> PaymentPlanListOut:
    subquery = build_filtered_subquery(params)

    total_row = session.execute(
        select(
            func.count().label("total"),
            cast(func.coalesce(func.sum(subquery.c.amount_due_fen), 0), BigInteger).label("due"),
            cast(
                func.coalesce(func.sum(subquery.c.amount_received_fen), 0), BigInteger
            ).label("received"),
            cast(func.coalesce(func.sum(subquery.c.outstanding_fen), 0), BigInteger).label("outstanding"),
        ).select_from(subquery)
    ).one()

    rows = session.execute(
        select(subquery)
        .order_by(*order_expressions(subquery, params.sort))
        .offset((params.page - 1) * params.page_size)
        .limit(params.page_size)
    ).mappings()

    items = [PaymentPlanItemOut.model_validate(dict(row)) for row in rows]

    by_status = {
        str(status): int(count)
        for status, count in session.execute(
            select(subquery.c.status, func.count())
            .select_from(subquery)
            .group_by(subquery.c.status)
            .order_by(subquery.c.status)
        ).all()
    }
    by_invoice_status = {
        str(invoice_status): int(count)
        for invoice_status, count in session.execute(
            select(subquery.c.invoice_status, func.count())
            .select_from(subquery)
            .group_by(subquery.c.invoice_status)
            .order_by(subquery.c.invoice_status)
        ).all()
    }

    summary = SummaryOut(
        amount_due_total_fen=int(total_row.due),
        amount_received_total_fen=int(total_row.received),
        outstanding_total_fen=int(total_row.outstanding),
        by_status=by_status,
        by_invoice_status=by_invoice_status,
    )

    return PaymentPlanListOut(
        items=items,
        total=int(total_row.total),
        page=params.page,
        page_size=params.page_size,
        summary=summary,
        applied_filters=params.applied(),
    )
