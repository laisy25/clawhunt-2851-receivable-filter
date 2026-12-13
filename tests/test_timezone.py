"""时区 / 精度 / 边界 / SQL 与 Python 一致性。

本文件把"逾期天数"这类计算的四件事各用参数化用例钉住：

1. **时区**：``today`` = 业务时区（``CRM_PAYMENT_TZ``，默认 ``Asia/Shanghai``）
   的日历日，不是 UTC 日、也不是数据库会话时区。同一个 UTC 时刻在
   ``Asia/Shanghai`` 与 ``UTC`` 下可能差一天，逾期天数随之差 1。
2. **精度**：按天，不按秒。同一天不同时刻（00:01 / 12:00 / 23:59）结果相同；
   跨业务时区零点才会 +1。
3. **边界**：到期当天 ``overdue_days=0``（不算逾期）；``overdue_days_min=0``
   仍包含"今天到期且未收"的期次，``overdue_days_min=1`` 才把它排除。
4. **SQL 与 Python 一致**：``overdue_days_expression`` 的数据库结果与
   ``overdue_days_python`` 的纯函数结果逐行相等；``overdue_days_min`` 的命中集合
   与 Python 按需求文字算出的真值集合完全相同。
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.clock import business_today, utc_now
from app.enums import NOT_OVERDUE_STATUSES
from app.models import PaymentPlanItem
from app.services.payment_plans import overdue_days_expression, overdue_days_python
from support import fetch, item_ids

#: conftest 把"今天"冻在这天（autouse 夹具写 CRM_PAYMENT_TODAY）
FROZEN = date(2026, 4, 30)


def _visible(world: dict) -> dict[str, object]:
    """14 行可见数据（``x_`` 前缀的是应被排除的软删除/合并/跨租户行）。"""
    return {k: v for k, v in world["items"].items() if not k.startswith("x_")}


# --------------------------------------------------------------------------- #
# 1. 时区：UTC 时刻 → 业务时区日历日
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "tz,instant,expected",
    [
        ("Asia/Shanghai", datetime(2026, 4, 30, 15, 59, tzinfo=timezone.utc), date(2026, 4, 30)),
        ("Asia/Shanghai", datetime(2026, 4, 30, 16, 0, tzinfo=timezone.utc), date(2026, 5, 1)),
        ("Asia/Shanghai", datetime(2026, 4, 30, 16, 30, tzinfo=timezone.utc), date(2026, 5, 1)),
        ("UTC", datetime(2026, 4, 30, 16, 30, tzinfo=timezone.utc), date(2026, 4, 30)),
        ("Asia/Tokyo", datetime(2026, 4, 30, 15, 30, tzinfo=timezone.utc), date(2026, 5, 1)),
        ("America/Los_Angeles", datetime(2026, 4, 30, 7, 30, tzinfo=timezone.utc), date(2026, 4, 30)),
    ],
)
def test_business_today_uses_configured_timezone(tz: str, instant: datetime, expected: date) -> None:
    assert business_today(instant, tz) == expected


@pytest.mark.parametrize(
    "tz,instant,expected_today,b_days,e_days",
    [
        # b 到期 2026-02-28；e 到期 2026-04-30（"今天"当天）
        ("Asia/Shanghai", datetime(2026, 4, 30, 16, 30, tzinfo=timezone.utc), date(2026, 5, 1), 62, 1),
        ("UTC", datetime(2026, 4, 30, 16, 30, tzinfo=timezone.utc), date(2026, 4, 30), 61, 0),
    ],
)
def test_api_overdue_days_follow_business_timezone(
    world, client, headers, app, monkeypatch, tz, instant, expected_today, b_days, e_days
):
    """同一个 UTC 时刻，业务时区不同 → "今天"不同 → 逾期天数差 1。"""
    monkeypatch.delenv("CRM_PAYMENT_TODAY", raising=False)
    monkeypatch.setenv("CRM_PAYMENT_TZ", tz)
    app.dependency_overrides[utc_now] = lambda: instant
    try:
        response = fetch(client, headers, {"page_size": 100})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["applied_filters"]["today"] == expected_today.isoformat()
        by_id = {row["id"]: row for row in payload["items"]}
        assert by_id[str(world["items"]["b"].id)]["overdue_days"] == b_days
        assert by_id[str(world["items"]["e"].id)]["overdue_days"] == e_days
    finally:
        app.dependency_overrides.pop(utc_now, None)


# --------------------------------------------------------------------------- #
# 2. 精度：按天，不按秒
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("hour,minute,second", [(0, 1, 0), (12, 0, 0), (23, 59, 59)])
def test_overdue_days_precision_is_whole_days(
    world, client, headers, app, monkeypatch, hour, minute, second
):
    """同一天的不同时刻，逾期天数完全相同（不会出现 61.4 天这种结果）。"""
    monkeypatch.delenv("CRM_PAYMENT_TODAY", raising=False)
    monkeypatch.setenv("CRM_PAYMENT_TZ", "UTC")
    instant = datetime(2026, 4, 30, hour, minute, second, tzinfo=timezone.utc)
    app.dependency_overrides[utc_now] = lambda: instant
    try:
        payload = fetch(client, headers, {"page_size": 100}).json()
        by_id = {row["id"]: row for row in payload["items"]}
        assert by_id[str(world["items"]["b"].id)]["overdue_days"] == 61
        assert payload["applied_filters"]["today"] == "2026-04-30"
    finally:
        app.dependency_overrides.pop(utc_now, None)


# --------------------------------------------------------------------------- #
# 3. 边界：到期当天算不算逾期
# --------------------------------------------------------------------------- #
def test_due_today_is_not_overdue(world, client, headers):
    """到期日 = 今天：``overdue_days`` 为 0，但期次本身仍在列表里。"""
    payload = fetch(client, headers, {"page_size": 100}).json()
    by_id = {row["id"]: row for row in payload["items"]}
    row = by_id[str(world["items"]["e"].id)]
    assert row["due_date"] == "2026-04-30"
    assert row["overdue_days"] == 0
    assert row["outstanding_fen"] > 0


@pytest.mark.parametrize("minimum,should_include", [(0, True), (1, False)])
def test_due_today_boundary_for_overdue_days_min(
    world, client, headers, minimum: int, should_include: bool
):
    """``overdue_days_min=0`` 含到期当天（已到期未收），``=1`` 才排除。"""
    payload = fetch(client, headers, {"overdue_days_min": minimum, "page_size": 100}).json()
    ids = item_ids(payload)
    target = str(world["items"]["e"].id)
    assert (target in ids) is should_include
    if should_include:
        assert {row["overdue_days"] for row in payload["items"] if row["id"] == target} == {0}


# --------------------------------------------------------------------------- #
# 4. SQL 与 Python 一致
# --------------------------------------------------------------------------- #
def test_sql_overdue_days_matches_python_reference(session, frozen_today):
    """库里的 CASE 表达式 vs 纯函数，全表每一行（含应被排除的行）逐一相等。"""
    rows = session.execute(
        select(
            PaymentPlanItem.id,
            PaymentPlanItem.due_date,
            PaymentPlanItem.amount_due_fen,
            PaymentPlanItem.amount_received_fen,
            PaymentPlanItem.status,
            overdue_days_expression(frozen_today).label("sql_overdue_days"),
        )
    ).all()
    assert len(rows) >= 20  # 14 可见 + 6 应被排除
    mismatches = [
        {
            "id": str(row.id),
            "due_date": row.due_date.isoformat(),
            "status": row.status,
            "sql": row.sql_overdue_days,
            "python": overdue_days_python(
                due_date=row.due_date,
                amount_due_fen=row.amount_due_fen,
                amount_received_fen=row.amount_received_fen,
                status=row.status,
                today=frozen_today,
            ),
        }
        for row in rows
        if row.sql_overdue_days
        != overdue_days_python(
            due_date=row.due_date,
            amount_due_fen=row.amount_due_fen,
            amount_received_fen=row.amount_received_fen,
            status=row.status,
            today=frozen_today,
        )
    ]
    assert mismatches == []


@pytest.mark.parametrize("minimum", [0, 1, 29, 30, 31, 60, 89, 90])
def test_overdue_days_min_filter_matches_python_truth_set(
    world, client, headers, frozen_today, minimum: int
):
    """接口筛出的集合 == Python 按"今天减到期日 ≥ N 且未结清"算出的真值集合。"""
    expected = {
        str(item.id)
        for item in _visible(world).values()
        if item.amount_received_fen < item.amount_due_fen
        and item.status not in NOT_OVERDUE_STATUSES
        and (frozen_today - item.due_date).days >= minimum
    }
    response = fetch(client, headers, {"overdue_days_min": minimum, "page_size": 100})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert item_ids(payload) == expected

    # N ≥ 1 时等价于"这些行的 overdue_days 都 ≥ N"（到期当天那条 overdue_days=0，
    # 只在 N=0 时被包含），顺带证明列表值与筛选值同源。
    if minimum >= 1:
        assert all(row["overdue_days"] >= minimum for row in payload["items"])
