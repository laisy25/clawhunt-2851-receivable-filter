"""测试公用小工具（不是夹具，纯函数）。"""

from __future__ import annotations

from typing import Iterable

URL = "/api/crm/payment-plans"


def fetch(client, headers, params: dict | Iterable[tuple[str, str]] | None = None):
    return client.get(URL, headers=headers, params=params or {})


def item_ids(payload: dict) -> set[str]:
    return {row["id"] for row in payload["items"]}


def keys_to_ids(world: dict, *keys: str) -> set[str]:
    return {str(world["items"][key].id) for key in keys}


def collect_all(client, headers, params: dict, page_size: int = 5) -> tuple[list[dict], dict]:
    """把某一组筛选条件下的所有分页都取回来，返回 (行, 第一页响应)。"""
    rows: list[dict] = []
    first: dict | None = None
    page = 1
    while True:
        query = dict(params)
        query.update({"page": page, "page_size": page_size})
        response = fetch(client, headers, query)
        assert response.status_code == 200, response.text
        payload = response.json()
        if first is None:
            first = payload
        rows.extend(payload["items"])
        if page * page_size >= payload["total"] or not payload["items"]:
            break
        page += 1
    assert first is not None
    return rows, first
