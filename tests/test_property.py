"""任意输入 + 标准答案可复算：接口结果必须与独立参考实现逐行、逐分一致。

参考实现不 import ``app.services``：它用 psycopg 把四张表的所有行读进内存，
在 Python 里重新做一遍过滤、逾期天数、排序、合计与计数。两边算法彼此独立，
任何一侧走偏（少一个条件、边界写成开区间、分页与汇总不同源）都会被抓出来。

随机源固定种子，失败可原样复现：
``python -m pytest tests/test_property.py -q``
"""

from __future__ import annotations

import calendar
import random
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg
import pytest

from support import collect_all, fetch

#: 与 conftest.FROZEN_TODAY 一致
TODAY = date(2026, 4, 30)
ORG_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-000000000001")

STATUSES = ("pending", "partially_received", "received", "overdue", "waived", "cancelled")
INVOICES = ("not_invoiced", "invoicing", "invoiced", "red_flushed")
SORTS = ("due_date", "-amount_due_fen", "-overdue_days", "contract_no")
NOT_OVERDUE = {"waived", "cancelled"}
KEYWORDS = ("HT-2026", "HT-2025-01", "ht-2026-0002", "云启", "苏州", "挚友", "科技", "数据")

_SQL = """
    SELECT i.id::text,
           i.org_id::text,
           i.installment_no,
           i.due_date,
           i.amount_due_fen,
           i.amount_received_fen,
           i.status,
           i.invoice_status,
           i.deleted_at,
           p.deleted_at,
           c.id::text,
           c.contract_no,
           c.deleted_at,
           co.name,
           co.merged_into_id::text,
           co.deleted_at
      FROM payment_plan_items i
      JOIN payment_plans p ON p.id = i.plan_id
      JOIN contracts c ON c.id = p.contract_id
      JOIN companies co ON co.id = c.company_id
"""


@dataclass(frozen=True)
class Row:
    id: str
    installment_no: int
    due_date: date
    amount_due_fen: int
    amount_received_fen: int
    status: str
    invoice_status: str
    contract_no: str
    company_name: str
    outstanding_fen: int
    overdue_days: int


def _load_rows(engine) -> list[Row]:
    """把四张表全量读出来，过滤前不做任何 SQL 筛选（参考实现的事实底稿）。"""
    url = engine.url.render_as_string(hide_password=False)
    url = url.replace("postgresql+psycopg://", "postgresql://")
    out: list[Row] = []
    with psycopg.connect(url) as conn:
        for raw in conn.execute(_SQL):
            (iid, org, inst, due, due_fen, recv_fen, status, inv,
             i_del, p_del, _cid, cno, c_del, cname, merged, co_del) = raw
            if org != str(ORG_ID):
                continue
            if any(x is not None for x in (i_del, p_del, c_del, co_del, merged)):
                continue  # 四处软删除 + 已合并企业
            unsettled = recv_fen < due_fen and status not in NOT_OVERDUE
            overdue = (TODAY - due).days if (unsettled and due < TODAY) else 0
            out.append(
                Row(
                    id=iid,
                    installment_no=inst,
                    due_date=due,
                    amount_due_fen=due_fen,
                    amount_received_fen=recv_fen,
                    status=status,
                    invoice_status=inv,
                    contract_no=cno,
                    company_name=cname,
                    outstanding_fen=due_fen - recv_fen,
                    overdue_days=overdue,
                )
            )
    return out


def _month_bounds(month: str) -> tuple[date, date]:
    year, mon = (int(part) for part in month.split("-"))
    return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])


def _expected(rows: list[Row], f: dict) -> list[Row]:
    """按需求文字逐条实现筛选与排序（不调用被测代码）。"""
    picked: list[Row] = []
    for r in rows:
        if f["status"] and r.status not in f["status"]:
            continue
        if f["invoice_status"] and r.invoice_status not in f["invoice_status"]:
            continue
        if f["due_from"] and r.due_date < f["due_from"]:
            continue
        if f["due_to"] and r.due_date > f["due_to"]:
            continue
        if f["due_month"]:
            first, last = _month_bounds(f["due_month"])
            if not (first <= r.due_date <= last):
                continue
        if f["overdue_days_min"] is not None:
            # 口径是"今天减到期日 ≥ N 且未结清"，不能直接拿 overdue_days 比：
            # 未到期行的 overdue_days 也是 0，但"今天减到期日"是负数。
            unsettled = (
                r.amount_received_fen < r.amount_due_fen and r.status not in NOT_OVERDUE
            )
            if not (unsettled and (TODAY - r.due_date).days >= f["overdue_days_min"]):
                continue
        if f["outstanding_only"] and r.amount_received_fen >= r.amount_due_fen:
            continue
        if f["amount_min_fen"] is not None and r.amount_due_fen < f["amount_min_fen"]:
            continue
        if f["amount_max_fen"] is not None and r.amount_due_fen > f["amount_max_fen"]:
            continue
        if f["q"]:
            needle = f["q"]
            hit = r.contract_no.upper().startswith(needle.upper()) or (
                needle.lower() in r.company_name.lower()
            )
            if not hit:
                continue
        picked.append(r)

    sort = f["sort"]
    if sort == "due_date":
        key = lambda r: (r.due_date, r.contract_no, r.installment_no, uuid.UUID(r.id))
    elif sort == "-amount_due_fen":
        key = lambda r: (-r.amount_due_fen, r.due_date, r.installment_no, uuid.UUID(r.id))
    elif sort == "-overdue_days":
        key = lambda r: (-r.overdue_days, r.due_date, r.installment_no, uuid.UUID(r.id))
    elif sort == "contract_no":
        key = lambda r: (r.contract_no, r.due_date, r.installment_no, uuid.UUID(r.id))
    else:  # pragma: no cover - 白名单由测试数据保证
        raise AssertionError("unexpected sort %r" % sort)
    return sorted(picked, key=key)


def _random_filters(rng: random.Random) -> dict:
    f = {
        "status": [],
        "invoice_status": [],
        "due_from": None,
        "due_to": None,
        "due_month": None,
        "overdue_days_min": None,
        "outstanding_only": False,
        "amount_min_fen": None,
        "amount_max_fen": None,
        "q": None,
        "sort": "due_date",
    }
    if rng.random() < 0.55:
        f["status"] = rng.sample(STATUSES, rng.randint(1, 3))
    if rng.random() < 0.45:
        f["invoice_status"] = rng.sample(INVOICES, rng.randint(1, 2))
    if rng.random() < 0.35:
        low = date(2026, 1, 10) + timedelta(days=rng.randint(0, 150))
        f["due_from"] = low
        f["due_to"] = low + timedelta(days=rng.randint(0, 90))
    if rng.random() < 0.30:
        f["due_month"] = rng.choice(
            ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]
        )
    if rng.random() < 0.45:
        f["overdue_days_min"] = rng.choice([0, 1, 29, 30, 31, 59, 60, 61, 90])
    if rng.random() < 0.40:
        f["outstanding_only"] = True
    if rng.random() < 0.40:
        low = rng.choice([0, 50_000, 250_000, 380_000, 600_000, 900_000, 1_200_000, 3_000_000])
        f["amount_min_fen"] = low
        f["amount_max_fen"] = low + rng.choice([0, 100_000, 500_000, 5_000_000])
    if rng.random() < 0.35:
        f["q"] = rng.choice(KEYWORDS)
    f["sort"] = rng.choice(SORTS)
    return f


def _to_params(f: dict) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = []
    if f["status"]:
        params.append(("status", ",".join(f["status"])))
    if f["invoice_status"]:
        params.append(("invoice_status", ",".join(f["invoice_status"])))
    if f["due_from"]:
        params.append(("due_from", f["due_from"].isoformat()))
    if f["due_to"]:
        params.append(("due_to", f["due_to"].isoformat()))
    if f["due_month"]:
        params.append(("due_month", f["due_month"]))
    if f["overdue_days_min"] is not None:
        params.append(("overdue_days_min", str(f["overdue_days_min"])))
    if f["outstanding_only"]:
        params.append(("outstanding_only", "true"))
    if f["amount_min_fen"] is not None:
        params.append(("amount_min_fen", str(f["amount_min_fen"])))
    if f["amount_max_fen"] is not None:
        params.append(("amount_max_fen", str(f["amount_max_fen"])))
    if f["q"]:
        params.append(("q", f["q"]))
    params.append(("sort", f["sort"]))
    return params


@pytest.fixture()
def dataset(factories, session, world) -> None:
    """在标准数据集之外补 10 行，让随机组合既有命中也有落空。"""
    first = factories.add_company(session, name="无锡数联信息技术有限公司")
    ct1 = factories.add_contract(session, company=first, contract_no="HT-2026-3001")
    plan1 = factories.add_plan(session, contract=ct1, company=first)
    for no, kwargs in enumerate(
        [
            dict(due_date=date(2026, 2, 28), amount_due_fen=1_000_000,
                 amount_received_fen=1_000_000, status="received", invoice_status="invoiced"),
            dict(due_date=date(2026, 3, 15), amount_due_fen=500_000, status="pending"),
            dict(due_date=date(2026, 4, 1), amount_due_fen=250_000, amount_received_fen=100_000,
                 status="partially_received", invoice_status="invoicing"),
            dict(due_date=date(2026, 5, 31), amount_due_fen=90_000,
                 status="waived", invoice_status="red_flushed"),
            dict(due_date=date(2026, 2, 1), amount_due_fen=70_000, status="cancelled"),
            dict(due_date=date(2026, 6, 30), amount_due_fen=3_000_000,
                 amount_received_fen=3_000_000, status="overdue"),
        ],
        start=1,
    ):
        factories.add_item(session, plan=plan1, installment_no=no, **kwargs)

    second = factories.add_company(session, name="常州恒创企业管理有限公司")
    ct2 = factories.add_contract(session, company=second, contract_no="HT-2025-3002")
    plan2 = factories.add_plan(session, contract=ct2, company=second)
    for no, kwargs in enumerate(
        [
            dict(due_date=date(2026, 1, 31), amount_due_fen=50_000, status="pending"),
            dict(due_date=date(2026, 4, 30), amount_due_fen=1_200_000,
                 amount_received_fen=400_000, status="pending", invoice_status="invoicing"),
            dict(due_date=date(2026, 3, 1), amount_due_fen=380_000, status="overdue"),
            dict(due_date=date(2026, 4, 15), amount_due_fen=600_000,
                 amount_received_fen=300_000, status="pending", invoice_status="red_flushed"),
        ],
        start=1,
    ):
        factories.add_item(session, plan=plan2, installment_no=no, **kwargs)
    session.commit()


def test_random_filter_combinations_match_reference(client, headers, engine, dataset):
    """40 组随机筛选：行集合、行内派生值、顺序、合计与计数全部与参考实现一致。"""
    rows = _load_rows(engine)
    assert len(rows) == 24  # 14 标准行 + 10 补充行

    rng = random.Random(20260430)
    for index in range(40):
        f = _random_filters(rng)
        expected = _expected(rows, f)
        params = _to_params(f) + [("page_size", "100")]
        response = fetch(client, headers, params)
        assert response.status_code == 200, response.text
        payload = response.json()
        label = "第 %d 组 %s" % (index, f)

        assert payload["total"] == len(expected), label
        assert [row["id"] for row in payload["items"]] == [r.id for r in expected], label
        for got, want in zip(payload["items"], expected):
            assert got["outstanding_fen"] == want.outstanding_fen, label
            assert got["overdue_days"] == want.overdue_days, label
            assert got["status"] == want.status, label
            assert got["invoice_status"] == want.invoice_status, label
            assert got["contract_no"] == want.contract_no, label
            assert got["company_name"] == want.company_name, label

        summary = payload["summary"]
        assert summary["amount_due_total_fen"] == sum(r.amount_due_fen for r in expected), label
        assert summary["amount_received_total_fen"] == sum(
            r.amount_received_fen for r in expected
        ), label
        assert summary["outstanding_total_fen"] == sum(r.outstanding_fen for r in expected), label
        assert summary["outstanding_total_fen"] == (
            summary["amount_due_total_fen"] - summary["amount_received_total_fen"]
        ), label

        by_status: dict[str, int] = {}
        by_invoice: dict[str, int] = {}
        for r in expected:
            by_status[r.status] = by_status.get(r.status, 0) + 1
            by_invoice[r.invoice_status] = by_invoice.get(r.invoice_status, 0) + 1
        assert summary["by_status"] == by_status, label
        assert summary["by_invoice_status"] == by_invoice, label


def test_random_pagination_concatenation_equals_full_result(client, headers, engine, dataset):
    """随机 page_size 逐页取回：拼接结果与整页结果、参考实现三者一致，无跳行无重复。"""
    rows = _load_rows(engine)
    rng = random.Random(20260431)
    for index in range(15):
        f = _random_filters(rng)
        f["sort"] = rng.choice(SORTS)
        expected = _expected(rows, f)
        size = rng.randint(1, 6)
        collected, first = collect_all(client, headers, _to_params(f), page_size=size)
        label = "第 %d 组 size=%d %s" % (index, size, f)

        assert first["total"] == len(expected), label
        assert first["page"] == 1 and first["page_size"] == size, label
        assert [r["id"] for r in collected] == [r.id for r in expected], label
        assert len({r["id"] for r in collected}) == len(collected), label


def test_random_scope_summary_matches_reference(client, headers, engine, dataset):
    """20 组随机口径：summary 与参考实现逐分一致，且不受分页影响。"""
    rows = _load_rows(engine)
    rng = random.Random(20260432)
    for index in range(20):
        f = _random_filters(rng)
        expected = _expected(rows, f)
        payload = fetch(client, headers, _to_params(f)).json()
        label = "第 %d 组 %s" % (index, f)

        assert payload["total"] == len(expected), label
        summary = payload["summary"]
        assert summary["amount_due_total_fen"] == sum(r.amount_due_fen for r in expected), label
        assert summary["amount_received_total_fen"] == sum(
            r.amount_received_fen for r in expected
        ), label
        assert summary["outstanding_total_fen"] == sum(r.outstanding_fen for r in expected), label

        by_status: dict[str, int] = {}
        by_invoice: dict[str, int] = {}
        for r in expected:
            by_status[r.status] = by_status.get(r.status, 0) + 1
            by_invoice[r.invoice_status] = by_invoice.get(r.invoice_status, 0) + 1
        assert summary["by_status"] == by_status, label
        assert summary["by_invoice_status"] == by_invoice, label
        # 换一个更小的 page_size，汇总不应变化
        paged = fetch(client, headers, _to_params(f) + [("page_size", "1")]).json()
        assert paged["summary"] == summary, label


def test_overdue_days_min_combined_with_outstanding_only(client, headers, engine, dataset):
    """交叉用例：逾期下限与"只返回未结清"同时开启，结果必须落在两者交集上。

    单参数各自有边界用例，但"逾期 30 天 + 未收"叠加时容易把两个条件写成 OR
    或漏掉未结清判定；这里按 5 组组合逐一和参考实现对齐。
    """
    rows = _load_rows(engine)
    for overdue_min, outstanding in [(30, True), (30, False), (0, True), (None, True), (60, True)]:
        f = {
            "status": [],
            "invoice_status": [],
            "due_from": None,
            "due_to": None,
            "due_month": None,
            "overdue_days_min": overdue_min,
            "outstanding_only": outstanding,
            "amount_min_fen": None,
            "amount_max_fen": None,
            "q": None,
            "sort": "-overdue_days",
        }
        expected = _expected(rows, f)
        payload = fetch(client, headers, _to_params(f) + [("page_size", "100")]).json()
        label = "overdue_days_min=%r outstanding_only=%r" % (overdue_min, outstanding)

        assert payload["total"] == len(expected), label
        assert [r["id"] for r in payload["items"]] == [r.id for r in expected], label
        for got in payload["items"]:
            if outstanding:
                assert got["outstanding_fen"] > 0, label
            if overdue_min is not None:
                assert got["overdue_days"] >= overdue_min, label
        summary = payload["summary"]
        assert summary["amount_due_total_fen"] == sum(r.amount_due_fen for r in expected), label
        assert summary["outstanding_total_fen"] == sum(r.outstanding_fen for r in expected), label
