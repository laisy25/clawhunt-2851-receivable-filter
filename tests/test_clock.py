"""冻结时间：逾期天数与 overdue_days_min 必须共用同一个"今天"。

两套冻结方式都覆盖：
* 环境变量 ``CRM_PAYMENT_TODAY``（运维重放历史对账单）；
* 依赖覆盖 ``get_today``（单测把时间钉死，不碰环境）。
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.clock import business_today, get_today
from support import fetch


def test_env_clock_moves_overdue_days(world, client, headers, monkeypatch):
    monkeypatch.setenv("CRM_PAYMENT_TODAY", "2026-03-01")
    payload = fetch(client, headers, {"sort": "due_date"}).json()
    assert payload["applied_filters"]["today"] == "2026-03-01"
    by_id = {row["id"]: row for row in payload["items"]}
    assert by_id[str(world["items"]["b"].id)]["overdue_days"] == 1  # 2026-02-28 → 1 天
    assert by_id[str(world["items"]["g"].id)]["overdue_days"] == 0  # 到期日还没到
    assert by_id[str(world["items"]["g"].id)]["status"] == "overdue"  # 库中值不变


def test_dependency_override_freezes_clock(world, client, headers, app):
    app.dependency_overrides[get_today] = lambda: date(2026, 3, 31)
    try:
        payload = fetch(client, headers, {"sort": "due_date"}).json()
        assert payload["applied_filters"]["today"] == "2026-03-31"
        by_id = {row["id"]: row for row in payload["items"]}
        assert by_id[str(world["items"]["b"].id)]["overdue_days"] == 31
        assert by_id[str(world["items"]["g"].id)]["overdue_days"] == 0
        assert by_id[str(world["items"]["h"].id)]["overdue_days"] == 29
    finally:
        app.dependency_overrides.pop(get_today, None)


def test_overdue_filter_and_column_agree_after_clock_shift(world, client, headers, app):
    """同一天口径下：筛出来的每一行 overdue_days 都 >= N，未筛出的都 < N（或不算逾期）。"""
    app.dependency_overrides[get_today] = lambda: date(2026, 3, 31)
    try:
        payload = fetch(client, headers, {"overdue_days_min": 30}).json()
        ids = {row["id"] for row in payload["items"]}
        assert ids == {
            str(world["items"][key].id) for key in ("b", "c", "d", "m")
        }
        assert all(row["overdue_days"] >= 30 for row in payload["items"])

        everything = fetch(client, headers, {"page_size": 100}).json()["items"]
        for row in everything:
            if row["id"] not in ids:
                assert row["overdue_days"] < 30
    finally:
        app.dependency_overrides.pop(get_today, None)


def test_default_clock_is_business_today_when_env_absent(monkeypatch):
    """没有 CRM_PAYMENT_TODAY 时，按业务时区（默认 Asia/Shanghai）取日历日。"""
    monkeypatch.delenv("CRM_PAYMENT_TODAY", raising=False)
    monkeypatch.setenv("CRM_PAYMENT_TZ", "Asia/Shanghai")
    assert get_today() == business_today(datetime.now(timezone.utc), "Asia/Shanghai")
