"""跑全部测试并把原始输出写入 ``evidence/tests.txt``（UTF-8 / LF）。

用法::

    DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans \
        python scripts/run_tests.py

脚本会自己建随机临时库并跑 ``alembic upgrade head``；跑完 DROP，
不污染 ``DATABASE_URL`` 指向的那个库。
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence" / "tests.txt"
DEFAULT_URL = "postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans"


def pg_version() -> str:
    """只记录主版本（如 ``16``）：小版本随环境漂移，写进证据只会制造噪声。"""
    import psycopg

    url = os.environ.get("DATABASE_URL", DEFAULT_URL)
    dsn = url.replace("postgresql+psycopg://", "postgresql://")
    try:
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            version = conn.execute("SHOW server_version").fetchone()[0]
            datctype = conn.execute(
                "SELECT datctype FROM pg_database WHERE datname = current_database()"
            ).fetchone()[0]
            return "%s (datctype=%s)" % (str(version).split(".")[0], datctype)
    except Exception as exc:  # 连不上也要在证据里留痕，不静默
        return "unavailable (%s)" % exc


def main() -> int:
    os.environ.setdefault("DATABASE_URL", DEFAULT_URL)
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        # 不加 -q：证据里保留逐条用例与最终汇总行
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    header = [
        "# S2-CRM-032 回款计划列表 · 测试证据",
        "# 生成时间(UTC): %s" % datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "# Python: %s / %s" % (platform.python_version(), platform.platform()),
        "# PostgreSQL server_version: %s" % pg_version(),
        "# 测试库: 每次运行自动创建随机临时库，跑完即 DROP（不落主库）",
        "# 建表方式: alembic upgrade head（不用 create_all，迁移脚本本身就是被验收对象）",
        "# 命令: %s -m pytest (cwd=%s)" % (sys.executable, ROOT),
        "# ---- pytest 原始输出 ----",
        "",
    ]
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text("\n".join(header) + output, encoding="utf-8", newline="\n")
    sys.stdout.write(output)
    print("\n[evidence] %s (%d bytes, utf-8)" % (EVIDENCE, EVIDENCE.stat().st_size))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
