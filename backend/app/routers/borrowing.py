"""报告借阅域 HTTP 接口。

与通用资源路由并列挂载在 /api/borrowing 下：借阅业务有自己的命令模型
（凭证、申请、交接、核验、核销、发布消费），不复用通用 CRUD 动作。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.borrowing import BorrowError, borrowing_service

router = APIRouter(prefix="/api/borrowing", tags=["报告借阅"])


class VoucherPayload(BaseModel):
    report_no: str = Field(alias="报告编号")
    purpose: str = Field(alias="借阅用途")
    holder: str = Field(alias="持有人")
    scope: list[str] = Field(default_factory=list, alias="授权章节")
    original_loan_quota: int = Field(default=0, alias="原件外借额度")
    voucher_no: str = Field(default="", alias="凭证编号")

    model_config = {"populate_by_name": True}


class OriginalPayload(BaseModel):
    report_no: str = Field(alias="报告编号")
    original_no: str = Field(alias="原件编号")
    certified_copies: list[str] = Field(default_factory=list, alias="已认证副本")
    uncertified_copies: list[str] = Field(default_factory=list, alias="未认证副本")

    model_config = {"populate_by_name": True}


class RequestPayload(BaseModel):
    report_no: str = Field(alias="报告编号")
    voucher_id: int = Field(alias="凭证id")
    window: str = Field(alias="受理窗口")
    applicant: str = Field(alias="申请人")
    requested_chapters: list[str] = Field(default_factory=list, alias="申请章节")
    request_no: str = Field(default="", alias="申请编号")

    model_config = {"populate_by_name": True}


class ChapterPayload(BaseModel):
    chapter: str = Field(alias="章节")
    copy_no: str = Field(alias="副本编号")

    model_config = {"populate_by_name": True}


class CertificatePayload(BaseModel):
    certificate_no: str = Field(alias="核验凭据编号")

    model_config = {"populate_by_name": True}


class PublishPayload(BaseModel):
    report_no: str = Field(alias="报告编号")

    model_config = {"populate_by_name": True}


def _ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": data}


def _fail(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message}


@router.post("/vouchers")
def issue_voucher(payload: VoucherPayload) -> dict[str, Any]:
    try:
        data = borrowing_service.issue_voucher(
            report_no=payload.report_no,
            purpose=payload.purpose,
            holder=payload.holder,
            scope=payload.scope,
            original_loan_quota=payload.original_loan_quota,
            voucher_no=payload.voucher_no,
        )
    except BorrowError as exc:
        return _fail(str(exc))
    return _ok(data)


@router.post("/originals")
def register_original(payload: OriginalPayload) -> dict[str, Any]:
    try:
        data = borrowing_service.register_original(
            report_no=payload.report_no,
            original_no=payload.original_no,
            certified_copies=payload.certified_copies,
            uncertified_copies=payload.uncertified_copies,
        )
    except BorrowError as exc:
        return _fail(str(exc))
    return _ok(data)


@router.post("/requests")
def create_request(payload: RequestPayload) -> dict[str, Any]:
    try:
        data = borrowing_service.create_request(
            report_no=payload.report_no,
            voucher_id=payload.voucher_id,
            window=payload.window,
            applicant=payload.applicant,
            requested_chapters=payload.requested_chapters,
            request_no=payload.request_no,
        )
    except BorrowError as exc:
        return _fail(str(exc))
    return _ok(data)


@router.post("/requests/{request_id}/accept")
def accept_request(request_id: int) -> dict[str, Any]:
    try:
        return _ok(borrowing_service.accept_request(request_id))
    except BorrowError as exc:
        return _fail(str(exc))


@router.post("/requests/{request_id}/chapters")
def deliver_chapter(request_id: int, payload: ChapterPayload) -> dict[str, Any]:
    try:
        data = borrowing_service.deliver_chapter(request_id, payload.chapter, payload.copy_no)
    except BorrowError as exc:
        return _fail(str(exc))
    return _ok(data)


@router.post("/requests/{request_id}/verification")
def complete_verification(request_id: int, payload: CertificatePayload) -> dict[str, Any]:
    try:
        data = borrowing_service.complete_verification(request_id, payload.certificate_no)
    except BorrowError as exc:
        return _fail(str(exc))
    return _ok(data)


@router.post("/requests/{request_id}/return")
def return_original(request_id: int) -> dict[str, Any]:
    try:
        data = borrowing_service.return_original(request_id)
    except BorrowError as exc:
        return _fail(str(exc))
    return _ok(data)


@router.post("/requests/{request_id}/archive")
def archive_borrow_registration(request_id: int) -> dict[str, Any]:
    try:
        data = borrowing_service.archive_borrow_registration(request_id)
    except BorrowError as exc:
        return _fail(str(exc))
    return _ok(data)


@router.get("/requests/{request_id}/resume")
def resume_request(request_id: int) -> dict[str, Any]:
    try:
        return _ok(borrowing_service.resume_request(request_id))
    except BorrowError as exc:
        return _fail(str(exc))


@router.post("/publish/consume")
def consume_on_publish(payload: PublishPayload) -> dict[str, Any]:
    return _ok(borrowing_service.consume_vouchers_on_publish(payload.report_no))


@router.get("/vouchers")
def list_vouchers(report_no: str = "") -> dict[str, Any]:
    return _ok({"items": borrowing_service.list_vouchers(report_no)})


@router.get("/requests")
def list_requests(report_no: str = "") -> dict[str, Any]:
    return _ok({"items": borrowing_service.list_requests(report_no)})


@router.get("/originals")
def list_originals() -> dict[str, Any]:
    return _ok({"items": borrowing_service.list_originals()})


@router.get("/events")
def list_events() -> dict[str, Any]:
    return _ok({"items": borrowing_service.list_events()})
