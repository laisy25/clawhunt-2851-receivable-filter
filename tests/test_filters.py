"""每个筛选参数至少一条用例（验收第 4 条），外加取值边界与组合。

测试名就是参数名，验收人可按名字逐项抽查：status / invoice_status /
company_id / contract_id / due_from / due_to / due_month / overdue_days_min /
outstanding_only / amount_min_fen / amount_max_fen / q。
"""

from __future__ import annotations

import pytest

from support import fetch, item_ids, keys_to_ids


def test_no_filter_returns_all_visible_rows(world, client, headers):
    response = fetch(client, headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 14
    assert len(payload["items"]) == 14


def test_filter_status_single_value(world, client, headers):
    payload = fetch(client, headers, {"status": "pending"}).json()
    assert item_ids(payload) == keys_to_ids(world, "b", "d", "e", "i", "j", "m", "n")
    assert payload["total"] == 7


def test_filter_status_repeated_params(world, client, headers):
    response = fetch(client, headers, [("status", "received"), ("status", "overdue")])
    assert response.status_code == 200
    assert item_ids(response.json()) == keys_to_ids(world, "a", "f", "g")


def test_filter_status_comma_separated(world, client, headers):
    payload = fetch(client, headers, {"status": "received,overdue"}).json()
    assert item_ids(payload) == keys_to_ids(world, "a", "f", "g")


def test_filter_status_ignores_duplicates(world, client, headers):
    payload = fetch(client, headers, {"status": "pending,pending"}).json()
    assert payload["applied_filters"]["status"] == ["pending"]
    assert payload["total"] == 7


def test_filter_status_unknown_value_is_422(world, client, headers):
    response = fetch(client, headers, {"status": "pending,bogus"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_status"
    assert error["field"] == "status"
    assert error["details"]["invalid"] == ["bogus"]
    assert "pending" in error["details"]["allowed"]


def test_filter_invoice_status_single_and_multi(world, client, headers):
    single = fetch(client, headers, {"invoice_status": "invoicing"}).json()
    assert item_ids(single) == keys_to_ids(world, "c", "h")

    multi = fetch(client, headers, {"invoice_status": "invoiced,invoicing"}).json()
    assert item_ids(multi) == keys_to_ids(world, "a", "c", "f", "h")


def test_filter_invoice_status_unknown_value_is_422(client, headers):
    response = fetch(client, headers, {"invoice_status": "done"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_invoice_status"


def test_filter_company_id(world, client, headers):
    payload = fetch(client, headers, {"company_id": str(world["companies"]["main"].id)}).json()
    assert item_ids(payload) == keys_to_ids(world, "a", "b", "i", "g", "h", "l", "m")
    assert payload["total"] == 7


def test_filter_contract_id(world, client, headers):
    payload = fetch(client, headers, {"contract_id": str(world["contracts"]["ct2"].id)}).json()
    assert item_ids(payload) == keys_to_ids(world, "c", "d", "j")


def test_filter_company_id_unknown_uuid_returns_empty(client, headers):
    payload = fetch(client, headers, {"company_id": "11111111-1111-4111-8111-111111111111"}).json()
    assert payload["total"] == 0
    assert payload["items"] == []


def test_filter_due_from(world, client, headers):
    payload = fetch(client, headers, {"due_from": "2026-06-01"}).json()
    assert item_ids(payload) == keys_to_ids(world, "i")


def test_filter_due_to(world, client, headers):
    payload = fetch(client, headers, {"due_to": "2026-01-31"}).json()
    assert item_ids(payload) == keys_to_ids(world, "k", "c")


def test_filter_due_range_is_inclusive_on_both_ends(world, client, headers):
    payload = fetch(client, headers, {"due_from": "2026-03-01", "due_to": "2026-03-31"}).json()
    assert item_ids(payload) == keys_to_ids(world, "d", "h", "g")


# --------------------------------------------------------------------------- #
# 验收 1：due_month 只返回该月首日至末日
# --------------------------------------------------------------------------- #
def test_acceptance_due_month_february_2026_bounds(world, client, headers):
    payload = fetch(client, headers, {"due_month": "2026-02"}).json()
    assert item_ids(payload) == keys_to_ids(world, "a", "b", "m")
    dates = sorted(row["due_date"] for row in payload["items"])
    assert dates == ["2026-02-01", "2026-02-10", "2026-02-28"]
    # 首日、末日都在内，前后一天都不在
    assert "2026-01-31" not in dates
    assert "2026-03-01" not in dates
    assert payload["applied_filters"]["due_month"] == "2026-02"


def test_acceptance_due_month_leap_february_2028_includes_29th(client, headers, session, factories):
    """2028 是闰年：2 月末必须是 29 日，不是 28 日。"""
    from datetime import date

    company = factories.add_company(session, name="闰年测试企业")
    contract = factories.add_contract(session, company=company, contract_no="HT-2028-0001")
    plan = factories.add_plan(session, contract=contract, company=company)
    factories.add_item(
        session, plan=plan, installment_no=1, due_date=date(2028, 2, 29), amount_due_fen=100_000
    )
    factories.add_item(
        session, plan=plan, installment_no=2, due_date=date(2028, 3, 1), amount_due_fen=100_000
    )
    factories.add_item(
        session, plan=plan, installment_no=3, due_date=date(2028, 1, 31), amount_due_fen=100_000
    )
    session.commit()

    payload = fetch(client, headers, {"due_month": "2028-02"}).json()
    assert [row["due_date"] for row in payload["items"]] == ["2028-02-29"]
    assert payload["total"] == 1


def test_filter_due_month_intersects_with_due_range(world, client, headers):
    payload = fetch(
        client, headers, {"due_month": "2026-02", "due_from": "2026-02-05"}
    ).json()
    assert item_ids(payload) == keys_to_ids(world, "b", "m")


@pytest.mark.parametrize("bad", ["2026-2", "2026-13", "2026/02", "199912", "2026-00"])
def test_filter_due_month_invalid_is_422(client, headers, bad):
    response = fetch(client, headers, {"due_month": bad})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_due_month"


# --------------------------------------------------------------------------- #
# 验收 3：overdue_days_min 边界（冻结时间 2026-04-30）
# --------------------------------------------------------------------------- #
def test_acceptance_overdue_days_min_boundary_30(world, client, headers):
    payload = fetch(client, headers, {"overdue_days_min": 30}).json()
    # g 到期 2026-03-31 正好逾期 30 天 → 计入；界限之外一天之内都不该出现
    assert item_ids(payload) == keys_to_ids(world, "b", "c", "d", "g", "h", "m")
    by_id = {row["id"]: row for row in payload["items"]}
    assert by_id[str(world["items"]["g"].id)]["overdue_days"] == 30
    assert str(world["items"]["n"].id) not in by_id  # 2026-04-01，仅 29 天


def test_acceptance_overdue_days_min_boundary_31_excludes_30(world, client, headers):
    payload = fetch(client, headers, {"overdue_days_min": 31}).json()
    assert item_ids(payload) == keys_to_ids(world, "b", "c", "d", "h", "m")


def test_filter_overdue_days_min_zero_includes_due_today(world, client, headers):
    payload = fetch(client, headers, {"overdue_days_min": 0}).json()
    assert item_ids(payload) == keys_to_ids(world, "b", "c", "d", "e", "g", "h", "m", "n")
    by_id = {row["id"]: row for row in payload["items"]}
    assert by_id[str(world["items"]["e"].id)]["overdue_days"] == 0


def test_filter_overdue_days_min_one_excludes_due_today(world, client, headers):
    payload = fetch(client, headers, {"overdue_days_min": 1}).json()
    assert item_ids(payload) == keys_to_ids(world, "b", "c", "d", "g", "h", "m", "n")


def test_filter_overdue_days_min_skips_settled_and_written_off(world, client, headers):
    """已结清（f）、减免（k）、作废（l）都不算逾期，即使到期日已过。"""
    payload = fetch(client, headers, {"overdue_days_min": 1}).json()
    ids = item_ids(payload)
    for key in ("f", "k", "l"):
        assert str(world["items"][key].id) not in ids
    assert payload["total"] == 7


def test_filter_overdue_days_min_negative_is_422(client, headers):
    response = fetch(client, headers, {"overdue_days_min": -1})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_overdue_days_min"


def test_filter_outstanding_only(world, client, headers):
    payload = fetch(client, headers, {"outstanding_only": "true"}).json()
    expected = keys_to_ids(world, "b", "c", "d", "e", "g", "h", "i", "j", "k", "l", "m", "n")
    assert item_ids(payload) == expected
    assert payload["total"] == 12
    assert all(row["outstanding_fen"] > 0 for row in payload["items"])


def test_filter_outstanding_only_false_is_ignored(world, client, headers):
    payload = fetch(client, headers, {"outstanding_only": "false"}).json()
    assert payload["total"] == 14


def test_filter_amount_min_fen(world, client, headers):
    payload = fetch(client, headers, {"amount_min_fen": 1_000_000}).json()
    assert item_ids(payload) == keys_to_ids(world, "a", "b", "c", "d", "i")


def test_filter_amount_max_fen(world, client, headers):
    payload = fetch(client, headers, {"amount_max_fen": 400_000}).json()
    assert item_ids(payload) == keys_to_ids(world, "j", "l", "m", "n")


def test_filter_amount_range_both_ends_inclusive(world, client, headers):
    payload = fetch(client, headers, {"amount_min_fen": 700_000, "amount_max_fen": 900_000}).json()
    assert item_ids(payload) == keys_to_ids(world, "e", "f", "h")


def test_filter_amount_range_reversed_is_422(client, headers):
    response = fetch(client, headers, {"amount_min_fen": 900_000, "amount_max_fen": 100_000})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_amount_range"


def test_filter_amount_negative_is_422(client, headers):
    response = fetch(client, headers, {"amount_min_fen": -1})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_amount_min_fen"


# --------------------------------------------------------------------------- #
# q：合同号前缀（不区分大小写）+ 企业名称模糊
# --------------------------------------------------------------------------- #
def test_filter_q_contract_no_prefix(world, client, headers):
    payload = fetch(client, headers, {"q": "HT-2026-000"}).json()
    assert item_ids(payload) == keys_to_ids(world, "a", "b", "i", "c", "d", "j")


def test_filter_q_contract_no_prefix_is_case_insensitive(world, client, headers):
    payload = fetch(client, headers, {"q": "ht-2026-0002"}).json()
    assert item_ids(payload) == keys_to_ids(world, "c", "d", "j")


def test_filter_q_company_name_fuzzy(world, client, headers):
    payload = fetch(client, headers, {"q": "澜图"}).json()
    assert item_ids(payload) == keys_to_ids(world, "c", "d", "j")


def test_filter_q_company_name_fuzzy_hits_all_contracts_of_company(world, client, headers):
    payload = fetch(client, headers, {"q": "云启"}).json()
    assert item_ids(payload) == keys_to_ids(world, "a", "b", "i", "g", "h", "l", "m")
    assert payload["total"] == 7


def test_filter_q_escapes_like_wildcards(world, client, headers):
    """``%`` 与 ``_`` 必须当普通字符，否则 q=% 会把全表捞出来。"""
    assert fetch(client, headers, {"q": "%"}).json()["total"] == 0
    assert fetch(client, headers, {"q": "_"}).json()["total"] == 0


def test_filter_q_blank_is_no_filter(world, client, headers):
    payload = fetch(client, headers, {"q": "   "}).json()
    assert payload["total"] == 14
    assert payload["applied_filters"]["q"] is None


def test_filter_q_combines_with_status(world, client, headers):
    payload = fetch(client, headers, {"q": "HT-2025-0123", "status": "pending"}).json()
    assert item_ids(payload) == keys_to_ids(world, "e", "n")


def test_filter_q_too_long_is_422(client, headers):
    response = fetch(client, headers, {"q": "K" * 65})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_q"


def test_filter_q_no_match(world, client, headers):
    payload = fetch(client, headers, {"q": "不存在的企业"}).json()
    assert payload["total"] == 0
    assert payload["summary"]["amount_due_total_fen"] == 0


# --------------------------------------------------------------------------- #
# 全部参数一起用
# --------------------------------------------------------------------------- #
def test_all_filters_combined(world, client, headers):
    response = fetch(
        client,
        headers,
        {
            "status": "pending",
            "invoice_status": "not_invoiced",
            "company_id": str(world["companies"]["main"].id),
            "contract_id": str(world["contracts"]["ct1"].id),
            "due_from": "2026-02-01",
            "due_to": "2026-02-28",
            "overdue_days_min": 30,
            "outstanding_only": "true",
            "amount_min_fen": 200_000,
            "amount_max_fen": 2_000_000,
            "q": "HT-2026-0001",
            "sort": "-overdue_days",
            "page": 1,
            "page_size": 50,
        },
    )
    assert response.status_code == 200, response.text
    assert item_ids(response.json()) == keys_to_ids(world, "b")
