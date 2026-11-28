"""报告借阅域服务：用途授权凭证与双窗口并发受理的全部业务规则。

设计要点
========
* 凭证（``PurposeVoucher``）承载"按用途的授权"，申请（``BorrowRequest``）是聚合根，
  报告原件（``ReportOriginal``）是唯一资源台账。
* 所有改变状态的命令都在 ``applied_commands`` 里登记 (命令类型 -> 事件编号)，
  丢弃响应后重放同一命令会原样返回首个事件，不产生第二次交接、第二次核销。
* 原件交接资格全库唯一：原件在库时两个窗口同时送交，按申请编号确定的受理次序，
  第一份取得交接资格，第二份收到带"等待环节"的回执。
"""
from __future__ import annotations

from typing import Any

from app.borrowing.models import (
    ORIGINAL_IN_CABINET,
    ORIGINAL_IN_REVIEW,
    ORIGINAL_ON_LOAN,
    PURPOSE_CHAPTER_REVIEW,
    PURPOSE_ORIGINAL_LOAN,
    PURPOSES,
    ST_CLOSED,
    ST_ORIGINAL_HANDED,
    ST_ORIGINAL_WAIT,
    ST_REJECTED,
    ST_REQUESTED,
    ST_REVIEW_COMPLETED,
    ST_REVIEW_DELIVERED,
    ST_RETURNED,
    VOUCHER_ACTIVE,
    BorrowError,
    BorrowRequest,
    ChapterDelivery,
    PurposeVoucher,
    ReportOriginal,
)

# 原件被另一窗口占走后，本窗口要等到的业务环节
WAIT_STAGE_ORIGINAL_RETURN = "原件归还回库环节"


class BorrowingService:
    def __init__(self, store: Any) -> None:
        # 复用全局内存仓库，借阅域使用独立表名，不影响既有 18 个模块
        self.store = store

    # ------------------------------------------------------------------
    # 表访问
    # ------------------------------------------------------------------
    @property
    def _vouchers(self) -> list[dict[str, Any]]:
        return self.store.rows("borrow_voucher")

    @property
    def _requests(self) -> list[dict[str, Any]]:
        return self.store.rows("borrow_request")

    @property
    def _originals(self) -> list[dict[str, Any]]:
        return self.store.rows("report_original")

    @property
    def _events(self) -> list[dict[str, Any]]:
        return self.store.rows("borrow_event")

    def _next_id(self, rows: list[dict[str, Any]]) -> int:
        return max((int(row.get("id", 0)) for row in rows), default=0) + 1

    def _next_event_no(self) -> str:
        # 事件编号与事件表主键共用同一序列，幂等重放不写新事件，编号不会错位
        return f"EVT-{len(self._events) + 1:04d}"

    def _record_event(self, event_type: str, payload: dict[str, Any]) -> str:
        event_no = self._next_event_no()
        self._events.append({"id": len(self._events) + 1, "事件编号": event_no,
                             "事件类型": event_type, "内容": payload})
        return event_no

    def _next_event(self) -> tuple[str, str]:
        """先占号再落表：需要把事件编号同时写进聚合根时使用。"""
        event_no = self._next_event_no()
        return event_no, event_no

    def _commit_event(self, event_no: str, event_type: str, payload: dict[str, Any]) -> None:
        self._events.append({"id": len(self._events) + 1, "事件编号": event_no,
                             "事件类型": event_type, "内容": payload})

    # ----- 实体读取 -----
    def _get_voucher(self, voucher_id: int) -> PurposeVoucher:
        for row in self._vouchers:
            if int(row["id"]) == voucher_id:
                return PurposeVoucher.from_dict(row)
        raise BorrowError(f"凭证 {voucher_id} 不存在")

    def _save_voucher(self, voucher: PurposeVoucher) -> None:
        for idx, row in enumerate(self._vouchers):
            if int(row["id"]) == voucher.id:
                self._vouchers[idx] = voucher.to_dict()
                return
        self._vouchers.append(voucher.to_dict())

    def _get_request(self, request_id: int) -> BorrowRequest:
        for row in self._requests:
            if int(row["id"]) == request_id:
                return BorrowRequest.from_dict(row)
        raise BorrowError(f"借阅申请 {request_id} 不存在")

    def _save_request(self, req: BorrowRequest) -> None:
        for idx, row in enumerate(self._requests):
            if int(row["id"]) == req.id:
                self._requests[idx] = req.to_dict()
                return
        self._requests.append(req.to_dict())

    def _get_original(self, report_no: str) -> ReportOriginal:
        for row in self._originals:
            if row["报告编号"] == report_no:
                return ReportOriginal.from_dict(row)
        raise BorrowError(f"报告 {report_no} 尚未建立原件台账")

    def _save_original(self, original: ReportOriginal) -> None:
        for idx, row in enumerate(self._originals):
            if int(row["id"]) == original.id:
                self._originals[idx] = original.to_dict()
                return
        self._originals.append(original.to_dict())

    # ==================================================================
    # 1. 授权入口：登记借阅用途凭证
    # ==================================================================
    def issue_voucher(
        self,
        *,
        report_no: str,
        purpose: str,
        holder: str,
        scope: list[str] | None = None,
        original_loan_quota: int = 0,
        voucher_no: str = "",
    ) -> dict[str, Any]:
        if purpose not in PURPOSES:
            raise BorrowError(f"借阅用途必须是 {' / '.join(PURPOSES)}")
        scope = [ch.strip() for ch in (scope or []) if ch.strip()]
        if purpose == PURPOSE_CHAPTER_REVIEW and not scope:
            raise BorrowError("章节查阅凭证必须写明授权章节")
        if purpose == PURPOSE_ORIGINAL_LOAN:
            if original_loan_quota <= 0:
                raise BorrowError("原件外借凭证必须给出大于 0 的外借额度")
            scope = []
        voucher_id = self._next_id(self._vouchers)
        voucher = PurposeVoucher(
            id=voucher_id,
            voucher_no=voucher_no or f"PZ-{voucher_id:04d}",
            report_no=report_no,
            purpose=purpose,
            holder=holder,
            scope=scope,
            original_loan_quota=original_loan_quota,
        )
        self._save_voucher(voucher)
        self._record_event("凭证签发", voucher.to_dict())
        return voucher.to_dict()

    def register_original(
        self, *, report_no: str, original_no: str,
        certified_copies: list[str] | None = None,
        uncertified_copies: list[str] | None = None,
    ) -> dict[str, Any]:
        for row in self._originals:
            if row["报告编号"] == report_no:
                raise BorrowError(f"报告 {report_no} 的原件台账已存在，盖章原件唯一")
        original = ReportOriginal(
            id=self._next_id(self._originals),
            report_no=report_no,
            original_no=original_no,
            certified_copies=list(certified_copies or []),
            uncertified_copies=list(uncertified_copies or []),
        )
        self._save_original(original)
        return original.to_dict()

    # ==================================================================
    # 2. 申请登记
    # ==================================================================
    def create_request(
        self,
        *,
        report_no: str,
        voucher_id: int,
        window: str,
        applicant: str,
        requested_chapters: list[str] | None = None,
        request_no: str = "",
    ) -> dict[str, Any]:
        voucher = self._get_voucher(voucher_id)
        if voucher.report_no != report_no:
            raise BorrowError("凭证与申请报告不一致，不能跨报告使用授权")
        if voucher.status != VOUCHER_ACTIVE:
            raise BorrowError(f"凭证 {voucher.voucher_no} 状态为{voucher.status}，不能再发起借阅申请")
        chapters = [ch.strip() for ch in (requested_chapters or []) if ch.strip()]
        if voucher.purpose == PURPOSE_CHAPTER_REVIEW:
            if not chapters:
                raise BorrowError("章节查阅申请必须注明拟查阅章节")
            for ch in chapters:
                voucher.ensure_chapter_allowed(ch)
        req_id = self._next_id(self._requests)
        req = BorrowRequest(
            id=req_id,
            request_no=request_no or f"JY-{req_id:04d}",
            report_no=report_no,
            voucher_id=voucher_id,
            window=window,
            applicant=applicant,
            purpose=voucher.purpose,
            requested_chapters=chapters,
        )
        self._save_request(req)
        self._record_event("申请登记", req.to_dict())
        return req.to_dict()

    # ==================================================================
    # 3. 窗口受理：原件在库时双窗口并发，决出唯一交接资格
    # ==================================================================
    def accept_request(self, request_id: int) -> dict[str, Any]:
        """窗口受理一笔申请。

        幂等语义：
        * 已取得原件交接资格的申请重送受理 → 原样重放首个受理事件；
        * 处于等待状态的申请重送 → 重新评估原件台账：回库则取得资格（新事件），
          仍被占用则重放原等待回执，不产生重复事件。
        """
        req = self._get_request(request_id)
        original = self._get_original(req.report_no)

        if req.original_handover_event and req.status != ST_ORIGINAL_WAIT:
            return self._receipt(req, req.applied_commands["受理"], idempotent_replay=True)

        if req.status == ST_ORIGINAL_WAIT:
            if not original.is_in_cabinet():
                # 原件仍未回库：等待回执幂等重放
                return self._receipt(
                    req, req.applied_commands["受理"],
                    idempotent_replay=True, waiting=True)
            # 原件已回库：等待结束，本窗口接手一次原件交接
            req.waiting_until_stage = ""
            req.waiting_reason = ""
        else:
            voucher = self._get_voucher(req.voucher_id)
            voucher.ensure_active()
            if not original.is_in_cabinet():
                return self._accept_wait(req, original)

        return self._acquire_handover(req, original)

    def _acquire_handover(self, req: BorrowRequest, original: ReportOriginal) -> dict[str, Any]:
        """原件在库时，本窗口取得该报告唯一一次原件交接资格。"""
        voucher = self._get_voucher(req.voucher_id)
        event_no = self._next_event_no()
        if req.purpose == PURPOSE_ORIGINAL_LOAN:
            voucher.ensure_original_allowed()
            original.location_status = ORIGINAL_ON_LOAN
            handover_desc = f"取得原件 {original.original_no} 外借交接资格"
        else:
            # 现场核验也要把唯一盖章原件调到核验台，核验期间同样独占
            original.location_status = ORIGINAL_IN_REVIEW
            handover_desc = f"取得原件 {original.original_no} 现场核验交接资格"
        original.holder_request_id = req.id
        req.original_no = original.original_no
        req.original_handover_event = event_no
        req.status = ST_ORIGINAL_HANDED
        req.mark_applied("受理", event_no)
        self._save_original(original)
        self._save_request(req)
        self._commit_event(event_no, "窗口受理-取得原件交接资格", {
            "申请编号": req.request_no, "窗口": req.window,
            "原件编号": original.original_no, "事件编号": event_no,
        })
        return self._receipt(req, event_no, handover=handover_desc)

    def _accept_wait(self, req: BorrowRequest, original: ReportOriginal) -> dict[str, Any]:
        """原件已被占走：出具等待回执，写明要等到哪个业务环节。"""
        event_no = self._record_event("窗口受理-等待原件", {
            "申请编号": req.request_no, "窗口": req.window,
            "持有申请": original.holder_request_id, "原件状态": original.location_status,
        })
        req.status = ST_ORIGINAL_WAIT
        req.waiting_until_stage = WAIT_STAGE_ORIGINAL_RETURN
        req.waiting_reason = (
            f"盖章原件 {original.original_no} 已由申请 {original.holder_request_id} "
            f"取得交接资格（{original.location_status}）；副本尚未认证，无法替代。"
            f"本次需等到「{WAIT_STAGE_ORIGINAL_RETURN}」，原件回库解除占用后再继续办理。"
        )
        req.mark_applied("受理", event_no)
        self._save_request(req)
        return self._receipt(req, event_no, waiting=True)

    # ==================================================================
    # 4. 章节现场交付（只对章节查阅凭证；只准看授权章节）
    # ==================================================================
    def deliver_chapter(self, request_id: int, chapter: str, copy_no: str) -> dict[str, Any]:
        req = self._get_request(request_id)
        command = f"章节交付:{chapter}"
        replay = req.already_applied(command)
        if replay:
            return self._receipt(req, replay, idempotent_replay=True)

        voucher = self._get_voucher(req.voucher_id)
        voucher.ensure_active()
        # 受理门槛：未取得原件交接资格（仍在等待回库）的窗口不能办理任何交付
        if req.status == ST_ORIGINAL_WAIT or not req.original_handover_event:
            raise BorrowError(
                f"申请 {req.request_no} 尚未取得交接资格，"
                f"需等到「{WAIT_STAGE_ORIGINAL_RETURN}」原件回库后才能继续章节交付"
            )
        # 硬约束：章节查阅凭证不能领原件，也不能取未授权章节（如水文章）
        voucher.ensure_chapter_allowed(chapter)
        if chapter not in req.requested_chapters:
            raise BorrowError(f"申请 {req.request_no} 未申报章节「{chapter}」")
        if chapter in req.delivered_chapters():
            raise BorrowError(f"章节「{chapter}」已交付，重复交付会突破授权上限")
        voucher.check_chapter_quota(chapter)

        # 只接受已认证副本；未认证副本不能用于章节交付
        original = self._get_original(req.report_no)
        if copy_no not in original.certified_copies:
            raise BorrowError(
                f"副本 {copy_no} 尚未认证，不能用于章节交付；"
                "现场查阅改用盖章原件或等待副本认证"
            )

        event_no = self._record_event("章节交付", {
            "申请编号": req.request_no, "章节": chapter,
            "副本编号": copy_no, "凭证编号": voucher.voucher_no,
        })
        req.chapter_deliveries.append(ChapterDelivery(chapter, copy_no, voucher.id))
        voucher.write_off_chapter(chapter)
        req.mark_applied(command, event_no)
        if req.pending_chapters():
            req.status = ST_REVIEW_DELIVERED
        else:
            req.status = ST_REVIEW_DELIVERED
        self._save_voucher(voucher)
        self._save_request(req)
        return self._receipt(req, event_no, chapter=chapter, copy_no=copy_no)

    # ==================================================================
    # 5. 现场核验完成：只给承载力章的核验凭据（不带走原件）
    # ==================================================================
    def complete_verification(self, request_id: int, certificate_no: str) -> dict[str, Any]:
        req = self._get_request(request_id)
        replay = req.already_applied("现场核验")
        if replay:
            return self._receipt(req, replay, idempotent_replay=True)

        if req.purpose != PURPOSE_CHAPTER_REVIEW:
            raise BorrowError("只有章节查阅（现场核验）申请才出具核验凭据")
        voucher = self._get_voucher(req.voucher_id)
        if not req.chapter_deliveries:
            raise BorrowError("尚无任何章节实际交付，不能出具核验凭据")
        original = self._get_original(req.report_no)
        if original.holder_request_id != req.id:
            raise BorrowError("原件不在本申请核验台上，不能完成核验")

        event_no = self._record_event("核验凭据出具", {
            "申请编号": req.request_no, "核验凭据编号": certificate_no,
            "核验章节": sorted(req.delivered_chapters()),
        })
        req.verification_certificate_no = certificate_no
        req.status = ST_REVIEW_COMPLETED
        req.mark_applied("现场核验", event_no)
        # 核验完成即释放原件，原件回柜
        original.location_status = ORIGINAL_IN_CABINET
        original.holder_request_id = None
        self._save_original(original)
        self._save_request(req)
        return self._receipt(req, event_no, certificate=certificate_no)

    # ==================================================================
    # 6. 原件归还
    # ==================================================================
    def return_original(self, request_id: int) -> dict[str, Any]:
        req = self._get_request(request_id)
        replay = req.already_applied("原件归还")
        if replay:
            return self._receipt(req, replay, idempotent_replay=True)

        if req.purpose != PURPOSE_ORIGINAL_LOAN:
            raise BorrowError("章节查阅申请不走外借归还流程")
        original = self._get_original(req.report_no)
        if original.holder_request_id != req.id or not req.original_no:
            raise BorrowError("本申请未持有原件，无可归还的交接记录")

        event_no = self._record_event("原件归还", {
            "申请编号": req.request_no, "原件编号": req.original_no,
        })
        original.location_status = ORIGINAL_IN_CABINET
        original.holder_request_id = None
        req.return_event = event_no
        req.status = ST_RETURNED
        req.waiting_until_stage = ""
        req.waiting_reason = ""
        req.mark_applied("原件归还", event_no)
        self._save_original(original)
        self._save_request(req)
        return self._receipt(req, event_no, returned=req.original_no)

    # ==================================================================
    # 7. 归档借阅登记：按原件实际交接 / 核验耗用分别核销授权
    # ==================================================================
    def archive_borrow_registration(self, request_id: int) -> dict[str, Any]:
        req = self._get_request(request_id)
        replay = req.already_applied("归档核销")
        if replay:
            return self._receipt(req, replay, idempotent_replay=True)

        voucher = self._get_voucher(req.voucher_id)
        original = self._get_original(req.report_no)
        write_off: dict[str, Any] = {}

        if req.purpose == PURPOSE_ORIGINAL_LOAN:
            if not req.original_no or not req.original_handover_event:
                raise BorrowError("没有原件实际交接记录，不能按原件外借核销")
            if original.holder_request_id == req.id:
                raise BorrowError("原件尚未归还，不能归档核销外借授权")
            voucher.ensure_original_allowed()
            voucher.write_off_original()
            write_off["原件核销"] = {"原件编号": req.original_no,
                                     "交接事件": req.original_handover_event}
        else:
            if not req.chapter_deliveries:
                raise BorrowError("没有章节实际交付/核验耗用，不能按章节查阅核销")
            write_off["章节核销"] = [item.to_dict() for item in req.chapter_deliveries]
            write_off["核验凭据"] = req.verification_certificate_no

        event_no = self._record_event("归档借阅登记核销", {
            "申请编号": req.request_no, "凭证编号": voucher.voucher_no, **write_off,
        })
        req.close_event = event_no
        req.status = ST_CLOSED
        req.mark_applied("归档核销", event_no)
        self._save_voucher(voucher)
        self._save_request(req)
        return self._receipt(req, event_no, write_off=write_off)

    # ==================================================================
    # 8. 勘察报告批准发布：消费借阅用途凭证
    # ==================================================================
    def consume_vouchers_on_publish(self, report_no: str) -> dict[str, Any]:
        """报告批准发布环节调用：该报告下所有仍有效的借阅用途凭证被消费。"""
        targets = [
            PurposeVoucher.from_dict(row) for row in self._vouchers
            if row["报告编号"] == report_no and row["状态"] == VOUCHER_ACTIVE
        ]
        event_no = self._record_event("报告批准发布消费凭证", {
            "报告编号": report_no, "消费凭证": [v.voucher_no for v in targets],
        })
        for voucher in targets:
            voucher.mark_consumed_by_publish(event_no)
            self._save_voucher(voucher)
        return {
            "报告编号": report_no,
            "事件编号": event_no,
            "已消费凭证": [v.voucher_no for v in targets],
        }

    # ==================================================================
    # 9. 中断重试：接回已办范围，禁止把章节抄送升级成原件借出
    # ==================================================================
    def resume_request(self, request_id: int) -> dict[str, Any]:
        """返回申请当前可继续的命令与已办范围；不改变任何状态。"""
        req = self._get_request(request_id)
        original = self._get_original(req.report_no)
        next_actions: list[str] = []
        if req.status == ST_ORIGINAL_WAIT:
            next_actions.append(f"等待「{WAIT_STAGE_ORIGINAL_RETURN}」后重新受理")
        elif req.purpose == PURPOSE_CHAPTER_REVIEW:
            if req.status == ST_ORIGINAL_HANDED:
                next_actions.append("deliver_chapter（按剩余授权章节继续交付）")
            if req.chapter_deliveries and req.status != ST_REVIEW_COMPLETED:
                next_actions.append("complete_verification")
            if req.status == ST_REVIEW_COMPLETED:
                next_actions.append("archive_borrow_registration")
        elif req.purpose == PURPOSE_ORIGINAL_LOAN:
            if req.status == ST_ORIGINAL_HANDED:
                next_actions.append("return_original")
            if req.status == ST_RETURNED:
                next_actions.append("archive_borrow_registration")
        if req.status == ST_CLOSED:
            next_actions = ["流程已关闭"]
        return {
            "申请编号": req.request_no,
            "状态": req.status,
            "借阅用途": req.purpose,
            "已交付章节": [item.to_dict() for item in req.chapter_deliveries],
            "已交接原件编号": req.original_no,
            "原件台账状态": original.to_dict(),
            "可继续动作": next_actions,
            "已执行命令": dict(req.applied_commands),
        }

    # ==================================================================
    # 查询
    # ==================================================================
    def list_vouchers(self, report_no: str = "") -> list[dict[str, Any]]:
        rows = self._vouchers
        if report_no:
            rows = [r for r in rows if r["报告编号"] == report_no]
        return [dict(r) for r in rows]

    def list_requests(self, report_no: str = "") -> list[dict[str, Any]]:
        rows = self._requests
        if report_no:
            rows = [r for r in rows if r["报告编号"] == report_no]
        return [dict(r) for r in rows]

    def list_originals(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._originals]

    def list_events(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._events]

    # ==================================================================
    # 回执
    # ==================================================================
    def _receipt(
        self, req: BorrowRequest, event_no: str, *,
        idempotent_replay: bool = False, waiting: bool = False, **extra: Any,
    ) -> dict[str, Any]:
        receipt: dict[str, Any] = {
            "ok": True,
            "事件编号": event_no,
            "申请编号": req.request_no,
            "受理窗口": req.window,
            "借阅用途": req.purpose,
            "申请状态": req.status,
            "幂等重放": idempotent_replay,
        }
        if waiting:
            receipt["取得原件交接资格"] = False
            receipt["等待环节"] = req.waiting_until_stage
            receipt["回执说明"] = req.waiting_reason
        else:
            receipt["取得原件交接资格"] = bool(req.original_handover_event)
        if req.waiting_reason and req.status == ST_ORIGINAL_WAIT:
            receipt["等待环节"] = req.waiting_until_stage
            receipt["回执说明"] = req.waiting_reason
        receipt.update(extra)
        return receipt
