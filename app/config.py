"""运行配置：全部从环境变量读取，代码里不出现任何连接串、口令或客户信息。

约定
----
* 变量名统一 ``CRM_PAYMENT_`` 前缀，避免与同进程内其他工单的配置撞名。
* :func:`Settings.from_env` 每次调用都重新读环境，便于测试按用例切换。
* 缺省值只用于本地开发/单测；生产必须显式注入 ``DATABASE_URL``。
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass

#: 本机开发缺省库（脚本与单测按它推导主机/端口，库名会被换成随机临时库）
DEFAULT_DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:55503/crm_payment_plans"

#: 仅供本地种子脚本使用的虚构租户/站点，真实环境由 S2-IAM 下发，代码里不写死
DEV_ORG_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-000000000001")
DEV_SITE_ID = uuid.UUID("9f2b6c1e-0000-4000-8000-0000000000a1")

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


def _str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    return default if raw is None or raw.strip() == "" else raw.strip()


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw.strip())


@dataclass(frozen=True)
class Settings:
    database_url: str
    #: 单条 SQL 的兜底超时（毫秒）。财务对账页要秒级返回，慢查询宁可快速失败。
    statement_timeout_ms: int
    page_size_default: int
    page_size_max: int

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=_str("DATABASE_URL", DEFAULT_DATABASE_URL),
            statement_timeout_ms=_int("CRM_PAYMENT_STATEMENT_TIMEOUT_MS", 5000),
            page_size_default=_int("CRM_PAYMENT_PAGE_SIZE_DEFAULT", DEFAULT_PAGE_SIZE),
            page_size_max=_int("CRM_PAYMENT_PAGE_SIZE_MAX", MAX_PAGE_SIZE),
        )
