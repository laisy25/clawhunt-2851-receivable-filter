"""往开发库灌一套虚构演示数据，便于按 README 的 curl 直接看效果。

    DATABASE_URL=... python scripts/seed_demo.py            # 清空后重灌
    DATABASE_URL=... python scripts/seed_demo.py --keep     # 只补齐，不清空

数据全部虚构：企业名、合同号、金额都是编的，不含任何真实企业或个人信息。
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_DATABASE_URL  # noqa: E402
from app.models import Company, Contract, PaymentPlan, PaymentPlanItem  # noqa: E402

ORG_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-000000000001")
SITE_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-0000000000a1")
NOW = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)


def main(argv: list[str]) -> int:
    keep = "--keep" in argv
    engine = create_engine(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL), future=True)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with factory() as session:
        if not keep:
            session.execute(delete(PaymentPlanItem))
            session.execute(delete(PaymentPlan))
            session.execute(delete(Contract))
            session.execute(delete(Company))
            session.commit()
            seed(session)
            print("已清空并重灌演示数据")
        else:
            seed(session)
            print("已补齐演示数据（--keep）")

        total = session.query(PaymentPlanItem).count()
        print("payment_plan_items: %d 行" % total)
        print()
        print("试试（PowerShell）:")
        print(
            '  curl.exe -s -H "X-User-Id: 9f2b6c1e-0000-4000-8000-0000000000c1" '
            '-H "X-Org-Id: %s" "http://127.0.0.1:8011/api/crm/payment-plans'
            '?due_month=2026-02&sort=-overdue_days"' % ORG_ID
        )
    engine.dispose()
    return 0


def seed(session: Session) -> None:
    yunqi = company(session, "杭州云启数据科技有限公司")
    lantu = company(session, "苏州澜图空间管理有限公司")
    puzhen = company(session, "挚友文化传播（上海）有限公司")

    ct1 = contract(session, yunqi, "HT-2026-0001")
    ct2 = contract(session, lantu, "HT-2026-0002")
    ct3 = contract(session, puzhen, "HT-2025-0123")

    p1 = plan(session, ct1, yunqi)
    p2 = plan(session, ct2, lantu)
    p3 = plan(session, ct3, puzhen)

    item(session, p1, 1, date(2026, 2, 1), 1_200_000, 1_200_000, "received", "invoiced", "FP-2026-02-0001")
    item(session, p1, 2, date(2026, 2, 28), 1_800_000, 0, "pending", "not_invoiced", None)
    item(session, p1, 3, date(2026, 6, 1), 1_500_000, 0, "pending", "not_invoiced", None)
    item(session, p2, 1, date(2026, 1, 31), 2_400_000, 800_000, "partially_received", "invoicing", "FP-2026-01-0001")
    item(session, p2, 2, date(2026, 3, 1), 3_000_000, 0, "pending", "not_invoiced", None)
    item(session, p2, 3, date(2026, 5, 15), 50_000, 0, "pending", "not_invoiced", None)
    item(session, p3, 1, date(2026, 4, 30), 900_000, 0, "pending", "not_invoiced", None)
    item(session, p3, 2, date(2026, 4, 1), 900_000, 900_000, "received", "invoiced", "FP-2026-04-0001")
    item(session, p3, 3, date(2026, 1, 15), 450_000, 0, "waived", "not_invoiced", None)
    item(session, p3, 4, date(2026, 3, 31), 600_000, 0, "overdue", "not_invoiced", None)
    session.commit()


def company(session: Session, name: str) -> Company:
    row = Company(
        org_id=ORG_ID, site_id=SITE_ID, name=name,
        created_at=NOW, created_by="seed", updated_at=NOW,
    )
    session.add(row)
    session.flush()
    return row


def contract(session: Session, company_row: Company, contract_no: str) -> Contract:
    row = Contract(
        org_id=ORG_ID, site_id=SITE_ID, company_id=company_row.id,
        contract_no=contract_no, signed_on=date(2025, 12, 1),
        created_at=NOW, created_by="seed", updated_at=NOW,
    )
    session.add(row)
    session.flush()
    return row


def plan(session: Session, contract_row: Contract, company_row: Company) -> PaymentPlan:
    row = PaymentPlan(
        org_id=ORG_ID, site_id=SITE_ID, contract_id=contract_row.id, company_id=company_row.id,
        plan_version=1, status="active", total_amount_fen=1,
        created_at=NOW, created_by="seed", updated_at=NOW,
    )
    session.add(row)
    session.flush()
    return row


def item(
    session: Session,
    plan_row: PaymentPlan,
    installment_no: int,
    due_date: date,
    amount_due_fen: int,
    amount_received_fen: int,
    status: str,
    invoice_status: str,
    invoice_no: str | None,
) -> None:
    session.add(
        PaymentPlanItem(
            org_id=ORG_ID,
            site_id=SITE_ID,
            plan_id=plan_row.id,
            installment_no=installment_no,
            due_date=due_date,
            amount_due_fen=amount_due_fen,
            amount_received_fen=amount_received_fen,
            status=status,
            invoice_status=invoice_status,
            invoice_no=invoice_no,
            created_at=NOW,
            created_by="seed",
            updated_at=NOW,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
