"""SQLAlchemy 2 模型：企业 / 合同 / 回款计划 / 分期期次。

本单只读列表与汇总，但四张表都要建：列表项里的 ``contract_no``、
``company_name`` 来自合同与企业，``installment_no`` 与金额来自期次。
相关表由 S2-CRM 的其他工单维护，本单只依赖其结构（见 README 对接点）。

设计取舍
--------
* 枚举统一 ``VARCHAR + CHECK``，不用 PG 原生 ENUM：增删值不必
  ``ALTER TYPE``，downgrade 也干净。
* 金额全整数分（BIGINT）；``CHECK 0 <= amount_received_fen <= amount_due_fen``
  保证"应收减实收"永不为负，列表与汇总不必再做钳位。
* 收款状态以库中值为准：期次过了到期日但库里还是 ``pending``，
  列表照样返回 ``pending``（逾期只体现为 ``overdue_days``），
  避免"查询时重新派生"导致同一行在不同页面显示不同状态。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, new_uuid
from .enums import (
    INVOICE_STATUS_VALUES,
    ITEM_STATUS_VALUES,
    PLAN_STATUS_VALUES,
    sql_in_list,
)


class Company(Base):
    """会员企业。``merged_into_id`` 指向合并后的主企业（S2-CRM 去重结果）。"""

    __tablename__ = "companies"
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        Index("ix_companies_org_name", "org_id", "name"),
        # q 里的企业名称模糊匹配走 pg_trgm；同名列若为 C locale 不产汉字
        # trigram，见 README「pg_trgm 与中文」一节（结果仍正确，只是退化为过滤）。
        Index(
            "ix_companies_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=new_uuid,
        server_default=text("gen_random_uuid()"),
    )
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: 合并去重：被合并企业保留行，指向主企业；列表必须排除这些行
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Contract(Base):
    """合同。合同号是财务对账的天然关键字，统一大写（CHECK 兜底）。"""

    __tablename__ = "contracts"
    __table_args__ = (
        CheckConstraint("contract_no = upper(contract_no)", name="contract_no_upper"),
        CheckConstraint("btrim(contract_no) = contract_no", name="contract_no_trimmed"),
        # 同一租户下合同号唯一；软删除的行让出号码
        Index(
            "uq_contracts_org_contract_no",
            "org_id",
            "contract_no",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # 合同号前缀查询（q=HT-2026）走这条：text_pattern_ops 才支持 LIKE 'x%'
        Index(
            "ix_contracts_contract_no_prefix",
            "contract_no",
            postgresql_ops={"contract_no": "text_pattern_ops"},
        ),
        Index("ix_contracts_org_company", "org_id", "company_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=new_uuid,
        server_default=text("gen_random_uuid()"),
    )
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("companies.id"), nullable=False
    )
    contract_no: Mapped[str] = mapped_column(String(64), nullable=False)
    signed_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentPlan(Base):
    """回款计划：一份合同在一个版本下的一组应收分期。"""

    __tablename__ = "payment_plans"
    __table_args__ = (
        CheckConstraint("plan_version >= 1", name="plan_version_positive"),
        CheckConstraint("total_amount_fen >= 0", name="total_amount_non_negative"),
        CheckConstraint("status IN " + sql_in_list(PLAN_STATUS_VALUES), name="status_valid"),
        # 同一合同同一版本只有一条；软删除让出版本号
        Index(
            "uq_payment_plans_contract_version",
            "contract_id",
            "plan_version",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_payment_plans_org_company_status", "org_id", "company_id", "status"),
        Index("ix_payment_plans_contract", "contract_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=new_uuid,
        server_default=text("gen_random_uuid()"),
    )
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    contract_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("contracts.id"), nullable=False
    )
    #: 冗余企业 id：按企业筛计划不必回表合同（列表按 company_id 过滤很常用）
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("companies.id"), nullable=False
    )
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default=text("'draft'")
    )
    total_amount_fen: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentPlanItem(Base):
    """回款期次：一行 = 一期应收。列表接口的每一行就是它。"""

    __tablename__ = "payment_plan_items"
    __table_args__ = (
        CheckConstraint("installment_no >= 1", name="installment_no_positive"),
        CheckConstraint("amount_due_fen > 0", name="amount_due_positive"),
        CheckConstraint(
            "amount_received_fen >= 0 AND amount_received_fen <= amount_due_fen",
            name="received_within_due",
        ),
        CheckConstraint("status IN " + sql_in_list(ITEM_STATUS_VALUES), name="status_valid"),
        CheckConstraint(
            "invoice_status IN " + sql_in_list(INVOICE_STATUS_VALUES),
            name="invoice_status_valid",
        ),
        # 一期一行；软删除让出期号
        Index(
            "uq_payment_plan_items_plan_installment",
            "plan_id",
            "installment_no",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # 应收工作台主查询：租户 + 到期日 + 状态（默认排序按到期日）
        Index("ix_payment_plan_items_org_due_status", "org_id", "due_date", "status"),
        Index("ix_payment_plan_items_org_status", "org_id", "status"),
        Index("ix_payment_plan_items_org_invoice_status", "org_id", "invoice_status"),
        Index("ix_payment_plan_items_plan", "plan_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=new_uuid,
        server_default=text("gen_random_uuid()"),
    )
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("payment_plans.id", ondelete="CASCADE"),
        nullable=False,
    )
    #: 期次号（合同内的第几期），不随排序变化
    installment_no: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)

    amount_due_fen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount_received_fen: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default=text("'pending'")
    )
    invoice_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="not_invoiced", server_default=text("'not_invoiced'")
    )
    #: 发票号：未开票时为空，开了才写（可能一票对多期，故不唯一）
    invoice_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


#: Alembic target_metadata
TARGET_METADATA = Base.metadata

__all__ = [
    "Company",
    "Contract",
    "PaymentPlan",
    "PaymentPlanItem",
    "TARGET_METADATA",
]
