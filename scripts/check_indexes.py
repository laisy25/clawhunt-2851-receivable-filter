"""索引可用性证据：pg_trgm 与中文、以及 q 两条分支的执行计划。

为什么单独做这份证据
--------------------
``q`` 同时走两条路：合同号前缀（btree ``text_pattern_ops``）与企业名称模糊
（``pg_trgm`` GIN）。后者和库的 ``datctype`` 有关：C locale 下 pg_trgm 对
汉字不产出 trigram，``ILIKE '%中文%'`` 结果仍然正确，但拿不到索引加速；
用 ``zh-CN`` 或其他 UTF-8 且 ctype 正确的 locale 初始化库才能两者兼得。

本脚本把 ``show_trgm`` 结果和 ``EXPLAIN`` 一起留档，部署前照着看一眼。

    DATABASE_URL=... python scripts/check_indexes.py
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence" / "query-plans.txt"
DEFAULT_URL = "postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans"

QUERIES = {
    "企业名称模糊（单表，验证 pg_trgm GIN 可用）": (
        """
        SELECT id FROM companies
        WHERE name ILIKE '%云启%'
        """
    ),
    "合同号前缀（单表，验证 text_pattern_ops btree 可用）": (
        """
        SELECT id FROM contracts WHERE contract_no LIKE 'HT-2026-000%'
        """
    ),
    "q=HT-2026-000 合同号前缀": (
        """
        SELECT item.id FROM payment_plan_items item
        JOIN payment_plans plan ON plan.id = item.plan_id
        JOIN contracts contract ON contract.id = plan.contract_id
        JOIN companies company ON company.id = contract.company_id
        WHERE item.org_id = '9f2b6c1e-0000-4000-8000-000000000001'
          AND contract.contract_no LIKE 'HT-2026-000%'
        """
    ),
    "q=云启 企业名称模糊": (
        """
        SELECT item.id FROM payment_plan_items item
        JOIN payment_plans plan ON plan.id = item.plan_id
        JOIN contracts contract ON contract.id = plan.contract_id
        JOIN companies company ON company.id = contract.company_id
        WHERE item.org_id = '9f2b6c1e-0000-4000-8000-000000000001'
          AND company.name ILIKE '%云启%'
        """
    ),
    "默认列表（租户 + 到期日排序 + 分页）": (
        """
        SELECT item.id, item.due_date, item.amount_due_fen
        FROM payment_plan_items item
        JOIN payment_plans plan ON plan.id = item.plan_id
        JOIN contracts contract ON contract.id = plan.contract_id
        JOIN companies company ON company.id = contract.company_id
        WHERE item.org_id = '9f2b6c1e-0000-4000-8000-000000000001'
          AND item.deleted_at IS NULL AND plan.deleted_at IS NULL
          AND contract.deleted_at IS NULL AND company.deleted_at IS NULL
          AND company.merged_into_id IS NULL
        ORDER BY item.due_date, contract.contract_no, item.installment_no, item.id
        LIMIT 20
        """
    ),
}


def dsn() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_URL).replace("postgresql+psycopg://", "postgresql://")


def main() -> int:
    lines: list[str] = [
        "# S2-CRM-032 索引与执行计划证据",
        "# 生成时间(UTC): %s" % datetime.now(timezone.utc).isoformat(timespec="seconds"),
    ]
    with psycopg.connect(dsn()) as conn:
        version, datctype, datcollate = conn.execute(
            """
            SELECT version(), datctype, datcollate
            FROM pg_database WHERE datname = current_database()
            """
        ).fetchone()
        lines += ["# %s" % version, "# datctype=%s datcollate=%s" % (datctype, datcollate), ""]

        lines.append("== pg_trgm 与中文 ==")
        for probe in ("杭州云启数据科技有限公司", "HT-2026-0001", "苏州澜图"):
            trigrams = conn.execute("SELECT show_trgm(%s)", (probe,)).fetchone()[0]
            lines.append("  show_trgm(%r) = %s  (%d 个)" % (probe, trigrams, len(trigrams)))
        lines.append(
            "  说明: 汉字 trigram 非空 ⇒ ILIKE '%中文%' 可以走 ix_companies_name_trgm；"
        )
        lines.append(
            "        若为 0 个，说明库的 ctype 不识汉字（如 C locale），结果仍正确但会退化为顺序扫描。"
        )
        lines.append("")

        engine = create_engine(
            os.environ.get("DATABASE_URL", DEFAULT_URL), future=True
        )
        with engine.connect() as sqla_conn:
            # 数据量小的时候规划器一定选顺序扫描，关掉它才能看出"索引本身可用"
            sqla_conn.execute(text("SET enable_seqscan = off"))
            lines.append("== 执行计划（SET enable_seqscan = off，用于证明索引可被使用）==")
            for label, sql in QUERIES.items():
                lines.append("")
                lines.append("-- %s" % label)
                for (plan,) in sqla_conn.execute(text("EXPLAIN " + sql)).fetchall():
                    lines.append("   " + plan)
        engine.dispose()

    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(lines) + "\n"
    EVIDENCE.write_text(content, encoding="utf-8", newline="\n")
    sys.stdout.write(content)
    print("[evidence] %s (%d bytes, utf-8)" % (EVIDENCE, EVIDENCE.stat().st_size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
