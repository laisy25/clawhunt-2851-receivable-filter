"""错误路径：身份缺失、分页越界、区间颠倒、类型错误，全部走同一个错误信封。

前端只解析 ``error.code``（稳定标识），不看中文文案；``error.field`` 直接
对应查询参数名，能把红字定位到具体输入框。
"""

from __future__ import annotations

import pytest

from support import fetch

#: 金额列是 BIGINT：超过它的参数必须在参数层挡成 422，不能落到 SQL 上变成 500
BIGINT_MAX = 9_223_372_036_854_775_807


def test_missing_user_header_is_403(client):
    response = client.get("/api/crm/payment-plans", headers={"X-Org-Id": "9f2b6c1e-0000-4000-8000-000000000001"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "unauthenticated"


def test_missing_org_header_is_403(client, headers):
    headers.pop("X-Org-Id")
    response = client.get("/api/crm/payment-plans", headers=headers)
    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "missing_org_scope"
    assert error["field"] == "X-Org-Id"


def test_invalid_site_header_is_403(client, headers):
    headers["X-Site-Id"] = "not-a-uuid"
    response = client.get("/api/crm/payment-plans", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "invalid_site_scope"


@pytest.mark.parametrize(
    ("params", "code", "field"),
    [
        ({"page": 0}, "invalid_page", "page"),
        ({"page": -3}, "invalid_page", "page"),
        ({"page": 100_001}, "invalid_page", "page"),
        ({"page_size": 0}, "invalid_page_size", "page_size"),
        ({"page_size": 101}, "invalid_page_size", "page_size"),
        ({"page_size": -1}, "invalid_page_size", "page_size"),
        ({"due_from": "2026-04-01", "due_to": "2026-03-01"}, "invalid_due_range", "due_from"),
        ({"amount_min_fen": 10, "amount_max_fen": 1}, "invalid_amount_range", "amount_min_fen"),
        ({"overdue_days_min": -1}, "invalid_overdue_days_min", "overdue_days_min"),
        ({"overdue_days_min": 9_999}, "invalid_overdue_days_min", "overdue_days_min"),
        ({"amount_min_fen": -5}, "invalid_amount_min_fen", "amount_min_fen"),
    ],
)
def test_query_validation_errors(client, headers, params, code, field):
    response = fetch(client, headers, params)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == code
    assert error["field"] == field


def test_type_error_is_wrapped_in_same_envelope(client, headers):
    response = fetch(client, headers, {"page": "abc"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["field"] == "page"
    assert error["details"]["errors"][0]["type"] == "int_parsing"


def test_bad_uuid_is_wrapped_in_same_envelope(client, headers):
    response = fetch(client, headers, {"company_id": "123"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["field"] == "company_id"


def test_error_envelope_shape(client, headers):
    error = fetch(client, headers, {"sort": "nope"}).json()["error"]
    assert set(error) == {"code", "message", "field", "details"}
    assert isinstance(error["message"], str) and error["message"]


@pytest.mark.parametrize(
    ("params", "code", "field"),
    [
        ({"amount_min_fen": BIGINT_MAX + 1}, "invalid_amount_min_fen", "amount_min_fen"),
        ({"amount_max_fen": BIGINT_MAX + 1}, "invalid_amount_max_fen", "amount_max_fen"),
        ({"amount_min_fen": 10**25}, "invalid_amount_min_fen", "amount_min_fen"),
        ({"amount_max_fen": 10**25}, "invalid_amount_max_fen", "amount_max_fen"),
    ],
)
def test_amount_beyond_bigint_is_422_not_500(client, headers, params, code, field):
    """超出 BIGINT 的金额：参数层 422，而不是到库里报 bigint out of range（500）。"""
    response = fetch(client, headers, params)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == code
    assert error["field"] == field
    assert error["details"]["max"] == BIGINT_MAX


def test_amount_bigint_max_boundary_is_accepted(world, client, headers):
    """上限本身是合法值（含边界）：不能误伤成 422。"""
    above = fetch(client, headers, {"amount_min_fen": BIGINT_MAX})
    assert above.status_code == 200
    assert above.json()["total"] == 0
    below = fetch(client, headers, {"amount_max_fen": BIGINT_MAX})
    assert below.status_code == 200
    assert below.json()["total"] == 14


def test_unexpected_error_uses_same_envelope(app):
    """兜底 5xx 也走同一个信封：前端只认 error.code，5xx 不退化成纯文本。"""
    from fastapi.testclient import TestClient

    @app.get("/__boom")
    def _boom() -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as boom_client:
        response = boom_client.get("/__boom")
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert set(error) == {"code", "message", "field", "details"}
    assert error["details"] == {}


def test_health_and_ready(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json() == {"status": "ready"}


@pytest.mark.parametrize("nul_q", ["\x00", "abc\x00def"])
def test_q_with_nul_byte_is_422_not_500(client, headers, nul_q):
    """``q`` 里的 NUL：PostgreSQL 的 text 不接受，必须在参数层 422。"""
    response = fetch(client, headers, {"q": nul_q})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_q"
    assert error["field"] == "q"
    assert error["details"] == {"forbidden": "U+0000"}


def test_unknown_path_uses_same_envelope(client):
    """框架层的 404 也进统一信封：前端不需要为 404 写第二套解析。"""
    response = client.get("/api/crm/does-not-exist")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert set(error) == {"code", "message", "field", "details"}


def test_wrong_method_uses_same_envelope(client):
    """只读接口收到 POST → 405，但形状仍与 ApiError 一致。"""
    response = client.post("/api/crm/payment-plans")
    assert response.status_code == 405
    error = response.json()["error"]
    assert error["code"] == "method_not_allowed"
    assert response.headers.get("allow") == "GET"
