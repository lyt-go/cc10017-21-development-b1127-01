"""借阅域专用内存仓储。

借阅域不属于既有 18 个勘察业务模块，因此它的数据表不能放进全局 ``store``
（否则 /api/health、/api/overview 的模块计数会被污染）。这里提供与 ``Store``
相同的 ``rows(module)`` 访问方式，领域服务内部逻辑无需改动。
真实环境替换为数据库时，只需替换本仓储实现。
"""
from __future__ import annotations

from typing import Any


class BorrowingRepository:
    TABLES = ("borrow_voucher", "borrow_request", "report_original", "borrow_event")

    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {name: [] for name in self.TABLES}

    def rows(self, table: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(table, [])

    def reset(self) -> None:
        for name in self.TABLES:
            self._tables[name] = []


borrowing_repository = BorrowingRepository()
