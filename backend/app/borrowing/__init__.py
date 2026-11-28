"""报告借阅域：按用途授权的借阅凭证、双窗口并发受理与核销。"""
from __future__ import annotations

from app.borrowing.repository import borrowing_repository
from app.borrowing.service import BorrowError, BorrowingService

borrowing_service = BorrowingService(borrowing_repository)

__all__ = ["borrowing_service", "borrowing_repository", "BorrowingService", "BorrowError"]
