"""结构契约：迁移建出来的表/索引/约束必须支撑列表接口的三件事。

1. ``q`` 的企业名称模糊要能用 pg_trgm（GIN + gin_trgm_ops）；
2. ``q`` 的合同号前缀要能用 btree（text_pattern_ops，才支持 LIKE 'x%'）；
3. 软删除行不占唯一名额（部分唯一索引带 WHERE deleted_at IS NULL）。

这三条，光看代码看不出来，所以直接问库。
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.enums import INVOICE_STATUS_VALUES, ITEM_STATUS_VALUES

pytestmark = pytest.mark.usefixtures("frozen_today")


def _scalar(conn, sql: str, **params):
    return conn.execute(text(sql), params).scalar()


def test_pg_trgm_extension_installed(engine):
    with engine.connect() as conn:
        assert _scalar(
            conn,
            "SELECT count(*) FROM pg_extension WHERE extname = 'pg_trgm'",
        ) == 1


def test_company_name_trigram_index(engine):
    with engine.connect() as conn:
        definition = _scalar(
            conn,
            """
            SELECT indexdef FROM pg_indexes
            WHERE schemaname = current_schema() AND indexname = 'ix_companies_name_trgm'
            """,
        )
    assert definition is not None
    assert " USING gin " in definition
    assert "gin_trgm_ops" in definition


def test_contract_no_prefix_index_uses_text_pattern_ops(engine):
    with engine.connect() as conn:
        definition = _scalar(
            conn,
            """
            SELECT indexdef FROM pg_indexes
            WHERE schemaname = current_schema()
              AND indexname = 'ix_contracts_contract_no_prefix'
            """,
        )
    assert definition is not None
    assert "text_pattern_ops" in definition


def test_partial_unique_indexes_carry_soft_delete_predicate(engine):
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT indexname, indexdef FROM pg_indexes
                WHERE schemaname = current_schema()
                  AND indexname IN (
                    'uq_contracts_org_contract_no',
                    'uq_payment_plans_contract_version',
                    'uq_payment_plan_items_plan_installment'
                  )
                """
            )
        ).all()
    assert len(rows) == 3
    for _, definition in rows:
        assert "UNIQUE" in definition
        assert "WHERE (deleted_at IS NULL)" in definition


def test_status_check_constraints_match_enum(engine):
    with engine.connect() as conn:
        item_status = _scalar(
            conn,
            """
            SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conname = 'ck_payment_plan_items_status_valid'
            """,
        )
        invoice_status = _scalar(
            conn,
            """
            SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conname = 'ck_payment_plan_items_invoice_status_valid'
            """,
        )
    for value in ITEM_STATUS_VALUES:
        assert "'%s'" % value in item_status
    for value in INVOICE_STATUS_VALUES:
        assert "'%s'" % value in invoice_status


def test_amount_guards_prevent_negative_outstanding(engine):
    with engine.connect() as conn:
        definition = _scalar(
            conn,
            """
            SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conname = 'ck_payment_plan_items_received_within_due'
            """,
        )
    assert "amount_received_fen >= 0" in definition
    assert "amount_received_fen <= amount_due_fen" in definition


def test_due_date_index_supports_default_sort(engine):
    with engine.connect() as conn:
        definition = _scalar(
            conn,
            """
            SELECT indexdef FROM pg_indexes
            WHERE schemaname = current_schema()
              AND indexname = 'ix_payment_plan_items_org_due_status'
            """,
        )
    assert definition is not None
    assert "org_id" in definition and "due_date" in definition


def test_alembic_version_is_single_head(engine):
    with engine.connect() as conn:
        assert _scalar(conn, "SELECT count(*) FROM alembic_version") == 1
        assert _scalar(conn, "SELECT version_num FROM alembic_version") == "0001"
