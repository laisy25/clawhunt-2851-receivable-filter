"""把真实库里的列 / 约束 / 索引 / 扩展导出为 ``evidence/schema.txt``。

验收人不必装 psql：这份文件就是 ``alembic upgrade head`` 之后的实际结构。

    DATABASE_URL=... python scripts/dump_schema.py
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence" / "schema.txt"
DEFAULT_URL = "postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans"
TABLES = ("companies", "contracts", "payment_plans", "payment_plan_items")


def dsn() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_URL).replace("postgresql+psycopg://", "postgresql://")


def main() -> int:
    lines: list[str] = [
        "# S2-CRM-032 实际库结构（alembic upgrade head 之后）",
        "# 生成时间(UTC): %s" % datetime.now(timezone.utc).isoformat(timespec="seconds"),
    ]
    with psycopg.connect(dsn()) as conn:
        version = conn.execute("SHOW server_version").fetchone()[0]
        datctype = conn.execute(
            "SELECT datctype FROM pg_database WHERE datname = current_database()"
        ).fetchone()[0]
        lines.append("# PostgreSQL: %s (datctype=%s)" % (version, datctype))
        lines.append("# alembic_version: %s" % conn.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()[0])
        lines.append("")

        lines.append("== 扩展 ==")
        for name, ver in conn.execute(
            "SELECT extname, extversion FROM pg_extension ORDER BY extname"
        ).fetchall():
            lines.append("  %-16s %s" % (name, ver))
        lines.append("")

        for table in TABLES:
            lines.append("== 表 %s ==" % table)
            rows = conn.execute(
                """
                SELECT column_name, data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_name = %s
                ORDER BY ordinal_position
                """,
                (table,),
            ).fetchall()
            for name, data_type, nullable, default in rows:
                lines.append(
                    "  %-24s %-28s %-8s %s"
                    % (name, data_type, "NULL" if nullable == "YES" else "NOT NULL", default or "")
                )
            lines.append("  -- 约束 --")
            constraints = conn.execute(
                """
                SELECT conname, pg_get_constraintdef(oid)
                FROM pg_constraint
                WHERE conrelid = %s::regclass
                ORDER BY conname
                """,
                (table,),
            ).fetchall()
            for name, definition in constraints:
                lines.append("  %-46s %s" % (name, definition))
            lines.append("  -- 索引 --")
            indexes = conn.execute(
                """
                SELECT indexname, indexdef FROM pg_indexes
                WHERE schemaname = current_schema() AND tablename = %s
                ORDER BY indexname
                """,
                (table,),
            ).fetchall()
            for name, definition in indexes:
                lines.append("  %s" % definition)
            lines.append("")

    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    EVIDENCE.write_text(text, encoding="utf-8", newline="\n")
    sys.stdout.write(text)
    print("[evidence] %s (%d bytes, utf-8)" % (EVIDENCE, EVIDENCE.stat().st_size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
