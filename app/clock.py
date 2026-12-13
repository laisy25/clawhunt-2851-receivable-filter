""" "今天" 的注入点：业务时区 → 日历日。

列表里的 ``overdue_days`` 与筛选 ``overdue_days_min`` 都相对同一个"今天"。
把日期做成依赖而不是在 SQL 里写 ``current_date``：

* 单测能把时间冻在任意一天（``app.dependency_overrides[get_today]``）；
* 时区可配（``CRM_PAYMENT_TZ``，默认 ``Asia/Shanghai``），跨零点不会各算各的；
* 运维重放历史对账单时能用 ``CRM_PAYMENT_TODAY=2026-04-30`` 复现当时口径
  （显式日期直接生效，不再做时区换算）；
* 一次请求里列表、汇总、筛选共用同一个日期。

精度说明：``today`` 是**日历日**（date），所以逾期天数是整天数，
"今天 23:59 到期"与"今天 00:01 到期"都会得到同一天的结论；
只有跨过业务时区的零点才会 +1 天。
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends

#: 业务时区缺省值；客户在境内，财务口径按北京时间切日
DEFAULT_TZ = "Asia/Shanghai"


def get_business_tz_name() -> str:
    """业务时区名（IANA），从环境变量读；空值回退缺省。"""
    raw = os.environ.get("CRM_PAYMENT_TZ", "").strip()
    return raw or DEFAULT_TZ


def business_today(instant: datetime, tz_name: str) -> date:
    """把任意时刻折算成业务时区的日历日（纯函数，便于参数化测试）。"""
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(ZoneInfo(tz_name)).date()


def utc_now() -> datetime:
    """当前时刻（UTC, aware）。测试覆盖它即可冻住时间，不碰系统时钟。"""
    return datetime.now(timezone.utc)


def get_today(
    now: Annotated[datetime | None, Depends(utc_now)] = None,
) -> date:
    """请求级的"今天"。

    显式 ``CRM_PAYMENT_TODAY``（对账重放）优先；否则按业务时区把当前时刻折算成日历日。
    """
    raw = os.environ.get("CRM_PAYMENT_TODAY", "").strip()
    if raw:
        return date.fromisoformat(raw)
    return business_today(now if now is not None else utc_now(), get_business_tz_name())


__all__ = [
    "DEFAULT_TZ",
    "business_today",
    "get_business_tz_name",
    "get_today",
    "utc_now",
]
