"""排序白名单：due_date（默认）/ -amount_due_fen / -overdue_days / contract_no。"""

from __future__ import annotations

import pytest

from support import fetch


def ids_of(payload: dict) -> list[str]:
    return [row["id"] for row in payload["items"]]


def ordered(world: dict, *keys: str) -> list[str]:
    return [str(world["items"][key].id) for key in keys]


def test_default_sort_is_due_date_ascending(world, client, headers):
    payload = fetch(client, headers).json()
    assert payload["applied_filters"]["sort"] == "due_date"
    assert ids_of(payload) == ordered(
        world, "k", "c", "a", "m", "b", "d", "h", "g", "f", "n", "l", "e", "j", "i"
    )


def test_sort_due_date_explicit(world, client, headers):
    payload = fetch(client, headers, {"sort": "due_date"}).json()
    dates = [row["due_date"] for row in payload["items"]]
    assert dates == sorted(dates)


def test_sort_by_amount_desc(world, client, headers):
    payload = fetch(client, headers, {"sort": "-amount_due_fen"}).json()
    assert ids_of(payload) == ordered(
        world, "d", "c", "b", "i", "a", "f", "e", "h", "g", "k", "l", "n", "m", "j"
    )
    amounts = [row["amount_due_fen"] for row in payload["items"]]
    assert amounts == sorted(amounts, reverse=True)


def test_sort_by_overdue_days_desc(world, client, headers):
    payload = fetch(client, headers, {"sort": "-overdue_days"}).json()
    assert ids_of(payload) == ordered(
        world, "c", "m", "b", "d", "h", "g", "n", "k", "a", "f", "l", "e", "j", "i"
    )
    days = [row["overdue_days"] for row in payload["items"]]
    assert days == sorted(days, reverse=True)


def test_sort_by_contract_no(world, client, headers):
    payload = fetch(client, headers, {"sort": "contract_no"}).json()
    assert ids_of(payload) == ordered(
        world, "k", "f", "n", "e", "m", "h", "g", "l", "a", "b", "i", "c", "d", "j"
    )
    contract_nos = [row["contract_no"] for row in payload["items"]]
    assert contract_nos == sorted(contract_nos)


@pytest.mark.parametrize("bad", ["due_date desc", "amount_due_fen", "overdue_days", "id; DROP TABLE"])
def test_sort_not_in_whitelist_is_422(client, headers, bad):
    response = fetch(client, headers, {"sort": bad})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_sort"
    assert error["field"] == "sort"
    assert error["details"]["allowed"] == [
        "due_date",
        "-amount_due_fen",
        "-overdue_days",
        "contract_no",
    ]


def test_sort_stays_stable_across_pages(world, client, headers):
    seen: list[str] = []
    for page in range(1, 4):
        payload = fetch(client, headers, {"sort": "-overdue_days", "page": page, "page_size": 5}).json()
        seen.extend(ids_of(payload))
    assert seen == ordered(
        world, "c", "m", "b", "d", "h", "g", "n", "k", "a", "f", "l", "e", "j", "i"
    )
