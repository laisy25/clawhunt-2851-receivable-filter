"""迁移往返证据：临时库里 ``upgrade head → downgrade base → upgrade head → check``。

    DATABASE_URL=... python scripts/alembic_roundtrip.py   → evidence/alembic.txt

用临时库，跑完 DROP；记录每步的原始输出，证明"能升、能退、退干净后还能再升"，
以及 ``alembic check`` 无漂移。
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence" / "alembic.txt"
DEFAULT_URL = "postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans"


def url_with_db(dbname: str) -> str:
    parsed = urlparse(os.environ.get("DATABASE_URL", DEFAULT_URL))
    return urlunparse((parsed.scheme, parsed.netloc, "/" + dbname, "", "", ""))


def admin_dsn() -> str:
    parsed = urlparse(os.environ.get("DATABASE_URL", DEFAULT_URL))
    return urlunparse((parsed.scheme.split("+")[0], parsed.netloc, "/postgres", "", "", ""))


def alembic(*args: str, url: str) -> tuple[int, str]:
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
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def object_counts(url: str) -> tuple[int, int]:
    dsn = url.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(dsn) as conn:
        tables = conn.execute(
            """
            SELECT count(*) FROM information_schema.tables
            WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'
              AND table_name <> 'alembic_version'
            """
        ).fetchone()[0]
        indexes = conn.execute(
            "SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema()"
        ).fetchone()[0]
        return tables, indexes


def main() -> int:
    name = "crm_pp_mig_%s" % uuid.uuid4().hex[:10]
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        conn.execute('CREATE DATABASE "%s"' % name)
    url = url_with_db(name)
    lines = [
        "# S2-CRM-032 迁移往返证据",
        "# 生成时间(UTC): %s" % datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "# 临时库: %s（跑完 DROP）" % name,
        "",
    ]
    try:
        steps = [
            ("upgrade head", ("upgrade", "head")),
            ("downgrade base", ("downgrade", "base")),
            ("upgrade head（再次）", ("upgrade", "head")),
            ("check", ("check",)),
            ("heads", ("heads",)),
        ]
        for label, args in steps:
            code, out = alembic(*args, url=url)
            tables, indexes = object_counts(url)
            lines.append("== alembic %s ==  (rc=%d)" % (label, code))
            lines.append("  表数=%d 索引数=%d" % (tables, indexes))
            lines.append(out or "(无输出)")
            lines.append("")
            if code != 0:
                raise SystemExit("步骤失败: %s" % label)
    finally:
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            conn.execute('DROP DATABASE IF EXISTS "%s" WITH (FORCE)' % name)

    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(lines) + "\n"
    EVIDENCE.write_text(content, encoding="utf-8", newline="\n")
    sys.stdout.write(content)
    print("[evidence] %s (%d bytes, utf-8)" % (EVIDENCE, EVIDENCE.stat().st_size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
