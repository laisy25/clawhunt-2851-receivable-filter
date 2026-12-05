"""对真实运行的服务发几次请求，把状态码与响应体留档（evidence/smoke.txt）。

前置：另开一个终端起服务

    DATABASE_URL=... CRM_PAYMENT_TODAY=2026-04-30 \\
        python -m uvicorn app.main:app --host 127.0.0.1 --port 8011

然后

    python scripts/smoke_http.py http://127.0.0.1:8011

``CRM_PAYMENT_TODAY`` 把"今天"钉在 2026-04-30，演示数据的逾期天数才可复现。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence" / "smoke.txt"

ORG_ID = "9f2b6c1e-0000-4000-8000-000000000001"
USER_ID = "9f2b6c1e-0000-4000-8000-0000000000c1"

REQUESTS = [
    ("默认列表（第一页）", "/api/crm/payment-plans", {}),
    ("验收 1：due_month=2026-02", "/api/crm/payment-plans", {"due_month": "2026-02"}),
    ("验收 3：overdue_days_min=30（今天=2026-04-30）", "/api/crm/payment-plans", {"overdue_days_min": 30}),
    ("筛选：开票状态 + 只应收未收", "/api/crm/payment-plans",
     {"invoice_status": "invoicing,not_invoiced", "outstanding_only": "true"}),
    ("q=澜图（企业名称模糊）", "/api/crm/payment-plans", {"q": "澜图"}),
    ("q=HT-2026-000（合同号前缀）", "/api/crm/payment-plans", {"q": "HT-2026-000"}),
    ("排序：-amount_due_fen", "/api/crm/payment-plans", {"sort": "-amount_due_fen", "page_size": 3}),
    ("错误：sort 不在白名单", "/api/crm/payment-plans", {"sort": "amount_due_fen"}),
    ("错误：page_size=101", "/api/crm/payment-plans", {"page_size": 101}),
    ("错误：缺 X-Org-Id", "/api/crm/payment-plans", {}),
]


def main(argv: list[str]) -> int:
    base = argv[0] if argv else "http://127.0.0.1:8011"
    lines = [
        "# S2-CRM-032 运行态冒烟证据（真实 uvicorn + 真实 PostgreSQL 16.9）",
        "# 生成时间(UTC): %s" % datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "# 服务: %s  数据库: 见 README；CRM_PAYMENT_TODAY=2026-04-30" % base,
        "# 全部数据虚构，不含真实企业或个人信息",
        "",
    ]
    failures = 0
    # trust_env=False：本机环境里的 HTTP(S)_PROXY 常指向不可用地址，
    # 打回环地址必须绕开它们，否则 httpx 在构造代理挂载时就报 Invalid port。
    with httpx.Client(base_url=base, timeout=10.0, trust_env=False) as client:
        for label, path, params in REQUESTS:
            headers = {"X-User-Id": USER_ID, "X-Org-Id": ORG_ID}
            if "缺 X-Org-Id" in label:
                headers.pop("X-Org-Id")
            url = path + ("?" + urlencode(params) if params else "")
            response = client.get(url, headers=headers)
            lines.append("== %s ==" % label)
            lines.append("GET %s" % url)
            lines.append("HTTP %d" % response.status_code)
            try:
                payload = response.json()
            except ValueError:
                payload = {"raw": response.text[:500]}
            if response.status_code >= 400:
                failures += 1 if response.status_code >= 500 else 0
            lines.append(json.dumps(payload, ensure_ascii=False, indent=2)[:2400])
            lines.append("")
        health = client.get("/healthz")
        lines.append("== 存活探针 ==")
        lines.append("GET /healthz → HTTP %d %s" % (health.status_code, health.text))
        lines.append("")

    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.write("\n".join(lines[:20]))
    print("\n[evidence] %s (%d bytes, utf-8)" % (EVIDENCE, EVIDENCE.stat().st_size))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
