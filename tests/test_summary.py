"""验收 2：summary 三个合计与逐条整数相加相等；汇总不受分页影响。"""

from __future__ import annotations

from support import collect_all, fetch, keys_to_ids


def test_acceptance_summary_totals_equal_row_sums(world, client, headers):
    rows, payload = collect_all(client, headers, {}, page_size=3)
    summary = payload["summary"]

    assert len(rows) == payload["total"] == 14
    assert summary["amount_due_total_fen"] == sum(row["amount_due_fen"] for row in rows)
    assert summary["amount_received_total_fen"] == sum(
        row["amount_received_fen"] for row in rows
    )
    assert summary["outstanding_total_fen"] == sum(row["outstanding_fen"] for row in rows)
    # 本数据集预算好的绝对值，防止"两边一起算错"也能过
    assert summary["amount_due_total_fen"] == 14_430_000
    assert summary["amount_received_total_fen"] == 3_100_000
    assert summary["outstanding_total_fen"] == 11_330_000


def test_acceptance_summary_outstanding_equals_due_minus_received(client, headers):
    summary = fetch(client, headers).json()["summary"]
    assert (
        summary["outstanding_total_fen"]
        == summary["amount_due_total_fen"] - summary["amount_received_total_fen"]
    )


def test_summary_status_and_invoice_counts(world, client, headers):
    summary = fetch(client, headers).json()["summary"]
    assert summary["by_status"] == {
        "pending": 7,
        "overdue": 1,
        "partially_received": 2,
        "received": 2,
        "waived": 1,
        "cancelled": 1,
    }
    assert summary["by_invoice_status"] == {"invoicing": 2, "invoiced": 2, "not_invoiced": 10}
    assert sum(summary["by_status"].values()) == 14
    assert sum(summary["by_invoice_status"].values()) == 14


def test_summary_follows_filters(client, headers):
    payload = fetch(client, headers, {"status": "received"}).json()
    summary = payload["summary"]
    assert payload["total"] == 2
    assert summary["amount_due_total_fen"] == 2_100_000
    assert summary["amount_received_total_fen"] == 2_100_000
    assert summary["outstanding_total_fen"] == 0
    assert summary["by_status"] == {"received": 2}
    assert summary["by_invoice_status"] == {"invoiced": 2}


def test_summary_follows_outstanding_only(client, headers):
    summary = fetch(client, headers, {"outstanding_only": "true"}).json()["summary"]
    assert summary["amount_due_total_fen"] == 12_330_000
    assert summary["amount_received_total_fen"] == 1_000_000
    assert summary["outstanding_total_fen"] == 11_330_000


def test_summary_does_not_change_with_pagination(client, headers):
    first = fetch(client, headers, {"page": 1, "page_size": 2}).json()
    last = fetch(client, headers, {"page": 7, "page_size": 2}).json()
    beyond = fetch(client, headers, {"page": 99, "page_size": 2}).json()

    assert first["summary"] == last["summary"] == beyond["summary"]
    assert beyond["items"] == []
    assert beyond["total"] == 14


def test_default_page_size_is_20(client, headers):
    payload = fetch(client, headers).json()
    assert payload["page"] == 1
    assert payload["page_size"] == 20


def test_page_size_max_100_is_accepted(world, client, headers):
    payload = fetch(client, headers, {"page_size": 100}).json()
    assert payload["page_size"] == 100
    assert payload["total"] == 14


def test_pagination_slices_are_disjoint_and_complete(world, client, headers):
    seen: list[str] = []
    for page in range(1, 6):
        payload = fetch(client, headers, {"page": page, "page_size": 3}).json()
        seen.extend(row["id"] for row in payload["items"])
    expected = {str(world["items"][key].id) for key in "abcdefghijklmn"}
    assert len(seen) == 14
    assert len(set(seen)) == 14
    assert set(seen) == expected


def test_item_fields_and_types(client, headers):
    payload = fetch(client, headers, {"q": "HT-2026-0001", "sort": "due_date"}).json()
    row = payload["items"][0]
    assert set(row) == {
        "id",
        "contract_id",
        "contract_no",
        "company_id",
        "company_name",
        "installment_no",
        "due_date",
        "amount_due_fen",
        "amount_received_fen",
        "outstanding_fen",
        "overdue_days",
        "status",
        "invoice_status",
        "invoice_no",
    }
    assert isinstance(row["amount_due_fen"], int)
    assert isinstance(row["outstanding_fen"], int)
    assert isinstance(row["overdue_days"], int)
    assert row["due_date"] == "2026-02-01"
    assert row["invoice_no"] == "FP-2026-02-0001"

    unpaid = fetch(client, headers, {"status": "pending", "sort": "due_date"}).json()["items"][0]
    assert unpaid["invoice_no"] is None


def test_applied_filters_echo(world, client, headers):
    payload = fetch(
        client,
        headers,
        {
            "status": "pending",
            "due_month": "2026-02",
            "overdue_days_min": 30,
            "sort": "-overdue_days",
            "page": 2,
            "page_size": 5,
        },
    ).json()
    applied = payload["applied_filters"]
    assert applied["status"] == ["pending"]
    assert applied["due_month"] == "2026-02"
    assert applied["overdue_days_min"] == 30
    assert applied["sort"] == "-overdue_days"
    assert applied["today"] == "2026-04-30"
    assert payload["page"] == 2 and payload["page_size"] == 5


def test_outstanding_only_summary_matches_rows(world, client, headers):
    rows, payload = collect_all(client, headers, {"outstanding_only": "true"}, page_size=4)
    summary = payload["summary"]
    assert len(rows) == 12
    assert summary["outstanding_total_fen"] == sum(row["outstanding_fen"] for row in rows)
    assert all(row["outstanding_fen"] > 0 for row in rows)


def test_contract_summary(world, client, headers):
    payload = fetch(
        client, headers, {"contract_id": str(world["contracts"]["ct3"].id)}
    ).json()
    assert payload["summary"]["amount_due_total_fen"] == 2_550_000
    assert keys_to_ids(world, "e", "f", "k", "n") == {row["id"] for row in payload["items"]}
