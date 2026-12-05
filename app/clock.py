""""今天"的注入点。

列表里的 ``overdue_days`` 与筛选 ``overdue_days_min`` 都相对同一个"今天"。
把日期做成依赖而不是在 SQL 里写 ``current_date``：

* 单测能把时间冻在任意一天（``app.dependency_overrides[get_today]``）；
* 运维重放历史对账单时能用 ``CRM_PAYMENT_TODAY=2026-04-30`` 复现当时口径；
* 同一次请求里列表、汇总、筛选共用同一个日期，不会跨零点点错一天。
"""

from __future__ import annotations

import os
from datetime import date


def get_today() -> date:
    raw = os.environ.get("CRM_PAYMENT_TODAY", "").strip()
    if raw:
        return date.fromisoformat(raw)
    return date.today()


__all__ = ["get_today"]
