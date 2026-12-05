"""pytest 夹具：每个会话一个临时 PostgreSQL 库，用真实迁移建表。

为什么不用 SQLite / ``create_all``
----------------------------------
本单的验收依赖真实 PG 语义：``date - date`` 得整数天、``pg_trgm`` GIN 索引、
部分唯一索引、``ILIKE`` 的转义规则。SQLite 上没有一条能等价复现，
``create_all`` 又会绕开迁移脚本（等于把要验收的 DDL 验掉了）。所以：

* 用 ``alembic upgrade head`` 建表（迁移本身也是交付物）；
* 每个用例开始前 ``TRUNCATE`` 四张表，用例之间零污染；
* 临时库随会话销毁，机器上不留痕。

环境变量
--------
``DATABASE_URL``   参与库地址（默认本机 55503 的开发库），测试只取它的
                   主机/端口/账号，库名换成随机临时库。
``TEST_ADMIN_DSN`` 显式指定管理连接（默认由 DATABASE_URL 推导，库名换 postgres）。
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_DATABASE_URL  # noqa: E402
from app.db import get_session  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import Company, Contract, PaymentPlan, PaymentPlanItem  # noqa: E402

#: 固定"今天"：所有逾期断言都相对这一天，换机器/换日期结果不变
FROZEN_TODAY = date(2026, 4, 30)

#: 虚构租户 / 站点 / 操作人（无任何真实企业或个人信息）
ORG_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-000000000001")
SITE_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-0000000000a1")
OTHER_ORG_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-000000000002")
USER_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-0000000000c1")


def database_url() -> str:
    return os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL


def _admin_dsn() -> str:
    explicit = os.environ.get("TEST_ADMIN_DSN")
    if explicit:
        return explicit
    parsed = urlparse(database_url())
    return urlunparse((parsed.scheme.split("+")[0], parsed.netloc, "/postgres", "", "", ""))


def _with_db(url: str, dbname: str) -> str:
    parsed = urlparse(url)
    return urlunparse((parsed.scheme, parsed.netloc, "/" + dbname, "", "", ""))


def run_alembic(*args: str, url: str) -> subprocess.CompletedProcess:
    """以子进程跑 alembic CLI，和验收口径 ``alembic upgrade head`` 完全同一条路径。"""
    env = dict(os.environ)
    env["DATABASE_URL"] = url
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if proc.returncode != 0:
        raise AssertionError(
            "alembic %s 失败(rc=%s)\nSTDOUT:\n%s\nSTDERR:\n%s"
            % (" ".join(args), proc.returncode, proc.stdout, proc.stderr)
        )
    return proc


# --------------------------------------------------------------------------- #
# 库与会话
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def migrated_url() -> str:
    name = "crm_pp_test_%s" % uuid.uuid4().hex[:10]
    with psycopg.connect(_admin_dsn(), autocommit=True) as conn:
        conn.execute('CREATE DATABASE "%s"' % name)
    url = _with_db(database_url(), name)
    try:
        run_alembic("upgrade", "head", url=url)
        yield url
    finally:
        with psycopg.connect(_admin_dsn(), autocommit=True) as conn:
            conn.execute('DROP DATABASE IF EXISTS "%s" WITH (FORCE)' % name)


@pytest.fixture(scope="session")
def engine(migrated_url: str) -> Engine:
    eng = create_engine(migrated_url, future=True, pool_pre_ping=True)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch) -> date:
    """默认把"今天"冻在 2026-04-30（环境变量是运维重放同一套口径的入口）。"""
    monkeypatch.setenv("CRM_PAYMENT_TODAY", FROZEN_TODAY.isoformat())
    return FROZEN_TODAY


@pytest.fixture(autouse=True)
def clean_db(engine: Engine, frozen_today) -> None:
    """每个用例从空表开始，互不影响、顺序无关。"""
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE payment_plan_items, payment_plans, contracts, companies"
                " RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest.fixture()
def session(engine: Engine) -> Session:
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    db_session = factory()
    try:
        yield db_session
    finally:
        db_session.close()


@pytest.fixture()
def app(engine: Engine):
    application = create_app()
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    def _override_session():
        db_session = factory()
        try:
            yield db_session
        finally:
            db_session.close()

    application.dependency_overrides[get_session] = _override_session
    return application


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def headers() -> dict[str, str]:
    return {
        "X-User-Id": str(USER_ID),
        "X-Org-Id": str(ORG_ID),
        "X-Permissions": "crm.payment_plan.read",
    }


# --------------------------------------------------------------------------- #
# 造数（全部虚构）
# --------------------------------------------------------------------------- #
NOW = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
DELETED_AT = datetime(2025, 12, 31, 9, 0, 0, tzinfo=timezone.utc)


def add_company(
    session: Session,
    *,
    name: str,
    org_id: uuid.UUID = ORG_ID,
    site_id: uuid.UUID = SITE_ID,
    merged_into_id: uuid.UUID | None = None,
    deleted: bool = False,
) -> Company:
    row = Company(
        org_id=org_id,
        site_id=site_id,
        name=name,
        merged_into_id=merged_into_id,
        created_at=NOW,
        created_by="tester",
        updated_at=NOW,
        deleted_at=DELETED_AT if deleted else None,
    )
    session.add(row)
    session.flush()
    return row


def add_contract(
    session: Session,
    *,
    company: Company,
    contract_no: str,
    org_id: uuid.UUID = ORG_ID,
    site_id: uuid.UUID = SITE_ID,
    deleted: bool = False,
) -> Contract:
    row = Contract(
        org_id=org_id,
        site_id=site_id,
        company_id=company.id,
        contract_no=contract_no,
        signed_on=date(2025, 12, 1),
        created_at=NOW,
        created_by="tester",
        updated_at=NOW,
        deleted_at=DELETED_AT if deleted else None,
    )
    session.add(row)
    session.flush()
    return row


def add_plan(
    session: Session,
    *,
    contract: Contract,
    company: Company,
    org_id: uuid.UUID = ORG_ID,
    site_id: uuid.UUID = SITE_ID,
    deleted: bool = False,
    plan_version: int = 1,
) -> PaymentPlan:
    row = PaymentPlan(
        org_id=org_id,
        site_id=site_id,
        contract_id=contract.id,
        company_id=company.id,
        plan_version=plan_version,
        status="active",
        total_amount_fen=1,
        created_at=NOW,
        created_by="tester",
        updated_at=NOW,
        deleted_at=DELETED_AT if deleted else None,
    )
    session.add(row)
    session.flush()
    return row


def add_item(
    session: Session,
    *,
    plan: PaymentPlan,
    installment_no: int,
    due_date: date,
    amount_due_fen: int,
    amount_received_fen: int = 0,
    status: str = "pending",
    invoice_status: str = "not_invoiced",
    invoice_no: str | None = None,
    org_id: uuid.UUID = ORG_ID,
    site_id: uuid.UUID = SITE_ID,
    deleted: bool = False,
) -> PaymentPlanItem:
    row = PaymentPlanItem(
        org_id=org_id,
        site_id=site_id,
        plan_id=plan.id,
        installment_no=installment_no,
        due_date=due_date,
        amount_due_fen=amount_due_fen,
        amount_received_fen=amount_received_fen,
        status=status,
        invoice_status=invoice_status,
        invoice_no=invoice_no,
        created_at=NOW,
        created_by="tester",
        updated_at=NOW,
        deleted_at=DELETED_AT if deleted else None,
    )
    session.add(row)
    session.flush()
    return row


@pytest.fixture(autouse=True)
def world(session: Session) -> dict:
    """每个用例都先种好这套虚构数据（14 行可见 + 6 行应被排除）。

    可见行的分布是为验收点刻意摆的（详见 README「测试数据矩阵」）：
    2 月 3 行、3 月 3 行、4 月 4 行、1 月 2 行、5-6 月 2 行；
    逾期天数覆盖 0 / 29 / 30 / 59 / 60 / 61 / 79 / 89。
    """
    main = add_company(session, name="杭州云启数据科技有限公司")
    second = add_company(session, name="苏州澜图空间管理有限公司")
    third = add_company(session, name="挚友文化传播（上海）有限公司")
    merged = add_company(session, name="杭州云启数据科技（合并前）有限公司", merged_into_id=main.id)
    deleted_company = add_company(session, name="宁波老仓库运营管理有限公司", deleted=True)
    other_org_company = add_company(
        session, name="北京别家会员企业", org_id=OTHER_ORG_ID
    )

    ct1 = add_contract(session, company=main, contract_no="HT-2026-0001")
    ct2 = add_contract(session, company=second, contract_no="HT-2026-0002")
    ct3 = add_contract(session, company=third, contract_no="HT-2025-0123")
    ct4 = add_contract(session, company=main, contract_no="HT-2025-0124")
    ct_merged = add_contract(session, company=merged, contract_no="HT-2025-0999")
    ct_deleted_company = add_contract(session, company=deleted_company, contract_no="HT-2025-0777")
    ct_deleted_contract = add_contract(
        session, company=main, contract_no="HT-2025-0776", deleted=True
    )
    ct_other_org = add_contract(
        session,
        company=other_org_company,
        contract_no="HT-2026-7777",
        org_id=OTHER_ORG_ID,
        site_id=uuid.UUID("9f2b6c1e-0000-4000-8000-0000000000a2"),
    )

    p1 = add_plan(session, contract=ct1, company=main)
    p2 = add_plan(session, contract=ct2, company=second)
    p3 = add_plan(session, contract=ct3, company=third)
    p4 = add_plan(session, contract=ct4, company=main)
    p_merged = add_plan(session, contract=ct_merged, company=merged)
    p_deleted_plan = add_plan(session, contract=ct_deleted_company, company=deleted_company, deleted=True)
    p_deleted_company = add_plan(session, contract=ct_deleted_company, company=deleted_company)
    p_deleted_contract = add_plan(session, contract=ct_deleted_contract, company=main)
    p_other_org = add_plan(
        session,
        contract=ct_other_org,
        company=other_org_company,
        org_id=OTHER_ORG_ID,
        site_id=uuid.UUID("9f2b6c1e-0000-4000-8000-0000000000a2"),
    )

    def item(key: str, plan, **kwargs) -> None:
        rows[key] = add_item(session, plan=plan, **kwargs)

    rows: dict[str, PaymentPlanItem] = {}

    # ---- 可见行（14）----
    item("a", p1, installment_no=1, due_date=date(2026, 2, 1), amount_due_fen=1_200_000,
         amount_received_fen=1_200_000, status="received", invoice_status="invoiced",
         invoice_no="FP-2026-02-0001")
    item("b", p1, installment_no=2, due_date=date(2026, 2, 28), amount_due_fen=1_800_000)
    item("c", p2, installment_no=1, due_date=date(2026, 1, 31), amount_due_fen=2_400_000,
         amount_received_fen=800_000, status="partially_received", invoice_status="invoicing",
         invoice_no="FP-2026-01-0001")
    item("d", p2, installment_no=2, due_date=date(2026, 3, 1), amount_due_fen=3_000_000)
    item("e", p3, installment_no=1, due_date=date(2026, 4, 30), amount_due_fen=900_000)
    item("f", p3, installment_no=2, due_date=date(2026, 4, 1), amount_due_fen=900_000,
         amount_received_fen=900_000, status="received", invoice_status="invoiced",
         invoice_no="FP-2026-04-0001")
    item("g", p4, installment_no=1, due_date=date(2026, 3, 31), amount_due_fen=600_000,
         status="overdue")
    item("h", p4, installment_no=2, due_date=date(2026, 3, 2), amount_due_fen=700_000,
         amount_received_fen=200_000, status="partially_received", invoice_status="invoicing",
         invoice_no="FP-2026-03-0001")
    item("i", p1, installment_no=3, due_date=date(2026, 6, 1), amount_due_fen=1_500_000)
    item("j", p2, installment_no=3, due_date=date(2026, 5, 15), amount_due_fen=50_000)
    item("k", p3, installment_no=3, due_date=date(2026, 1, 15), amount_due_fen=450_000,
         status="waived")
    item("l", p4, installment_no=3, due_date=date(2026, 4, 10), amount_due_fen=380_000,
         status="cancelled")
    item("m", p4, installment_no=4, due_date=date(2026, 2, 10), amount_due_fen=250_000)
    item("n", p3, installment_no=4, due_date=date(2026, 4, 1), amount_due_fen=300_000)

    # ---- 应被排除（6）----
    item("x_merged", p_merged, installment_no=1, due_date=date(2026, 2, 11), amount_due_fen=111_000)
    item("x_deleted_plan", p_deleted_plan, installment_no=1, due_date=date(2026, 2, 12),
         amount_due_fen=112_000)
    item("x_deleted_company", p_deleted_company, installment_no=1, due_date=date(2026, 2, 13),
         amount_due_fen=113_000)
    item("x_deleted_contract", p_deleted_contract, installment_no=1, due_date=date(2026, 2, 18),
         amount_due_fen=117_000)
    item("x_deleted_item", p1, installment_no=9, due_date=date(2026, 2, 16), amount_due_fen=116_000,
         deleted=True)
    item("x_other_org", p_other_org, installment_no=1, due_date=date(2026, 2, 15),
         amount_due_fen=115_000, org_id=OTHER_ORG_ID,
         site_id=uuid.UUID("9f2b6c1e-0000-4000-8000-0000000000a2"))

    session.commit()

    return {
        "companies": {
            "main": main,
            "second": second,
            "third": third,
            "merged": merged,
            "deleted": deleted_company,
            "other_org": other_org_company,
        },
        "contracts": {
            "ct1": ct1,
            "ct2": ct2,
            "ct3": ct3,
            "ct4": ct4,
            "merged": ct_merged,
            "deleted_company": ct_deleted_company,
            "deleted_contract": ct_deleted_contract,
            "other_org": ct_other_org,
        },
        "plans": {
            "p1": p1,
            "p2": p2,
            "p3": p3,
            "p4": p4,
            "merged": p_merged,
            "other_org": p_other_org,
        },
        "items": rows,
    }


def ids(world: dict, *keys: str) -> set[str]:
    return {str(world["items"][key].id) for key in keys}


@pytest.fixture()
def factories():
    """造数函数集合：个别用例要在标准数据集之外补几行。"""
    from types import SimpleNamespace

    return SimpleNamespace(
        add_company=add_company,
        add_contract=add_contract,
        add_plan=add_plan,
        add_item=add_item,
        ORG_ID=ORG_ID,
        SITE_ID=SITE_ID,
    )


def visible_ids(world: dict) -> list[str]:
    """全部可见行 id，按默认排序（due_date, 合同号, 期次号, id）排好。"""
    return [
        str(world["items"][key].id)
        for key in ("k", "c", "a", "m", "b", "d", "h", "g", "f", "n", "l", "e", "j", "i")
    ]
