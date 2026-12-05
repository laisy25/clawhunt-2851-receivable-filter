"""数据范围与软删除：租户隔离、站点收窄、已合并/已删除行不进财务视图。"""

from __future__ import annotations

import uuid

from support import fetch


def test_soft_deleted_and_merged_rows_are_excluded(world, client, headers):
    payload = fetch(client, headers).json()
    returned = {row["id"] for row in payload["items"]}
    for key in (
        "x_merged",
        "x_deleted_plan",
        "x_deleted_company",
        "x_deleted_contract",
        "x_deleted_item",
        "x_other_org",
    ):
        assert str(world["items"][key].id) not in returned, key


def test_merged_company_is_not_searchable(world, client, headers):
    assert fetch(client, headers, {"q": "合并前"}).json()["total"] == 0


def test_soft_deleted_company_is_not_searchable(world, client, headers):
    assert fetch(client, headers, {"q": "宁波老仓库"}).json()["total"] == 0


def test_soft_deleted_contract_is_not_searchable(world, client, headers):
    assert fetch(client, headers, {"q": "HT-2025-0776"}).json()["total"] == 0


def test_soft_deleted_item_is_excluded_even_when_filtered_by_plan(world, client, headers):
    payload = fetch(
        client,
        headers,
        {"contract_id": str(world["contracts"]["ct1"].id), "sort": "due_date"},
    ).json()
    due_dates = [row["due_date"] for row in payload["items"]]
    assert "2026-02-16" not in due_dates  # 该行已被软删除
    assert due_dates == ["2026-02-01", "2026-02-28", "2026-06-01"]


def test_other_org_is_invisible(world, client, headers):
    payload = fetch(client, headers).json()
    assert all(row["company_name"] != "北京别家会员企业" for row in payload["items"])


def test_other_org_sees_only_its_own_rows(world, client):
    other_headers = {
        "X-User-Id": str(uuid.uuid4()),
        "X-Org-Id": str(world["items"]["x_other_org"].org_id),
        "X-Permissions": "crm.payment_plan.read",
    }
    payload = fetch(client, other_headers).json()
    assert payload["total"] == 1
    assert {row["id"] for row in payload["items"]} == {str(world["items"]["x_other_org"].id)}
    assert payload["items"][0]["company_name"] == "北京别家会员企业"


def test_org_scope_cannot_be_overridden_by_company_id(world, client, headers):
    """拿着别家企业的 id 也查不到：org_id 条件始终在 WHERE 里。"""
    payload = fetch(
        client, headers, {"company_id": str(world["companies"]["other_org"].id)}
    ).json()
    assert payload["total"] == 0


def test_site_scope_narrows_when_header_present(world, client, headers):
    headers["X-Site-Id"] = str(world["items"]["a"].site_id)
    assert fetch(client, headers).json()["total"] == 14

    headers["X-Site-Id"] = str(uuid.uuid4())
    payload = fetch(client, headers).json()
    assert payload["total"] == 0
    assert payload["applied_filters"]["site_id"] is not None


def test_status_is_returned_from_database_not_derived(world, client, headers):
    """逾期 61 天但库里是 pending 的期次，列表仍返回 pending（逾期只体现在 overdue_days）。"""
    payload = fetch(client, headers, {"status": "pending", "sort": "due_date"}).json()
    by_id = {row["id"]: row for row in payload["items"]}
    overdue_but_pending = by_id[str(world["items"]["b"].id)]
    assert overdue_but_pending["status"] == "pending"
    assert overdue_but_pending["overdue_days"] == 61

    overdue_row = fetch(client, headers, {"status": "overdue"}).json()["items"][0]
    assert overdue_row["status"] == "overdue"
    assert overdue_row["overdue_days"] == 30


def test_org_id_is_never_optional(world, client):
    response = client.get(
        "/api/crm/payment-plans",
        headers={"X-User-Id": str(uuid.uuid4()), "X-Org-Id": ""},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "missing_org_scope"
