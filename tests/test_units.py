"""纯函数单测：月份边界、LIKE 转义、多值解析、排序白名单。

这些逻辑一旦错，表现是"某个月的账少了一期"或"q 把全表捞出来"，
放在不连库的用例里跑得最快，也最容易被验收人复跑。
"""

from __future__ import annotations

from datetime import date

import pytest

from app.enums import (
    INVOICE_STATUS_VALUES,
    ITEM_STATUS_VALUES,
    NOT_OVERDUE_STATUSES,
    PLAN_STATUS_VALUES,
    InvoiceStatus,
    ItemStatus,
    PlanStatus,
)
from app.errors import ApiError
from app.services.payment_plans import (
    DEFAULT_SORT,
    SORT_KEYS,
    _split_multi,
    escape_like,
    parse_month,
)


def test_parse_month_first_and_last_day():
    assert parse_month("2026-02") == (date(2026, 2, 1), date(2026, 2, 28))
    assert parse_month("2028-02") == (date(2028, 2, 1), date(2028, 2, 29))
    assert parse_month("2026-04") == (date(2026, 4, 1), date(2026, 4, 30))
    assert parse_month("2026-12") == (date(2026, 12, 1), date(2026, 12, 31))
    assert parse_month("2026-01") == (date(2026, 1, 1), date(2026, 1, 31))


@pytest.mark.parametrize("bad", ["2026-2", "2026-13", "2026-00", "26-02", "2026-02-01", "", "2026"])
def test_parse_month_rejects_bad_input(bad):
    with pytest.raises(ApiError) as exc:
        parse_month(bad)
    assert exc.value.status_code == 422
    assert exc.value.code == "invalid_due_month"
    assert exc.value.field == "due_month"


def test_escape_like_neutralises_wildcards():
    assert escape_like("100%") == "100\\%"
    assert escape_like("a_b") == "a\\_b"
    assert escape_like("a\\b") == "a\\\\b"
    assert escape_like("云启") == "云启"


def test_split_multi_accepts_repeated_and_comma_values():
    assert _split_multi(["pending,overdue", "received"]) == ["pending", "overdue", "received"]
    assert _split_multi([" pending ", "pending"]) == ["pending"]
    assert _split_multi([""]) == []
    assert _split_multi(None) == []


def test_sort_whitelist_contract():
    assert SORT_KEYS == ("due_date", "-amount_due_fen", "-overdue_days", "contract_no")
    assert DEFAULT_SORT == "due_date"


def test_enum_values_match_database_check():
    assert ITEM_STATUS_VALUES == tuple(item.value for item in ItemStatus)
    assert INVOICE_STATUS_VALUES == tuple(item.value for item in InvoiceStatus)
    assert PLAN_STATUS_VALUES == tuple(item.value for item in PlanStatus)
    assert NOT_OVERDUE_STATUSES == ("waived", "cancelled")
