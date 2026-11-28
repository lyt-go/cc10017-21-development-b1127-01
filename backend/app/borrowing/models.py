"""报告借阅域的领域模型与业务规则。

业务背景
========
勘察报告办理交付时，借阅不再只看"能不能借"，而是按**用途**授权：

* ``CHAPTER_REVIEW`` 章节查阅凭证：只授权查阅指定章节（例如核验承载力章），
  持证人只能看被授权的章节，既不能凭同一凭证领走盖章原件，也不能取未授权章节
  （例如只授权承载力章时不得取水文章）。
* ``ORIGINAL_LOAN`` 原件外借凭证：授权将唯一盖章原件借出档案室。

核心不变量
----------
1. 同一份报告的盖章原件全库唯一，任一时刻只能对一份申请取得"原件交接资格"；
   已借原件不能对另一个申请并行再分配。
2. 所有生效交付范围之和不得超出各自有效授权（章节按章节名、原件按外借次数核销）。
3. 交付必须留下实际交付证据：章节交付记录实际章节与副本编号，原件交接记录原件编号。
4. 交付中断后重试必须接回已办范围：已做的章节抄送不能在重试时升级成原件借出，
   所有命令按 (申请, 命令类型) 幂等。
5. 勘察报告"批准发布"时消费借阅用途凭证；归档在办理借阅登记时，按原件实际交接或
   现场核验耗用分别核销授权。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# 用途与状态常量
# ---------------------------------------------------------------------------

PURPOSE_CHAPTER_REVIEW = "章节查阅"
PURPOSE_ORIGINAL_LOAN = "原件外借"
PURPOSES = (PURPOSE_CHAPTER_REVIEW, PURPOSE_ORIGINAL_LOAN)

# 借阅申请状态
ST_REQUESTED = "待受理"
ST_ORIGINAL_WAIT = "待原件回库"
ST_ORIGINAL_HANDED = "原件已交接"
ST_REVIEW_DELIVERED = "章节已交付"
ST_REVIEW_COMPLETED = "核验已完成"
ST_RETURNED = "原件已归还"
ST_CLOSED = "已核销关闭"
ST_REJECTED = "已驳回"

# 凭证状态
VOUCHER_ACTIVE = "有效"
VOUCHER_CONSUMED = "已消费"
VOUCHER_EXHAUSTED = "已核销"

# 原件占用状态
ORIGINAL_IN_CABINET = "在库"
ORIGINAL_ON_LOAN = "外借中"
ORIGINAL_IN_REVIEW = "现场核验中"


class BorrowError(Exception):
    """借阅业务规则被违反时抛出。"""


# ---------------------------------------------------------------------------
# 凭证：按用途授权
# ---------------------------------------------------------------------------

@dataclass
class PurposeVoucher:
    """借阅用途凭证：把"允许做什么"收敛在授权环节。

    ``scope`` 对章节查阅凭证是被授权章节名列表；原件外借凭证忽略章节限制。
    ``original_loan_quota`` 是允许交接原件的次数（外借凭证通常为 1）。
    """

    id: int
    voucher_no: str
    report_no: str
    purpose: str
    holder: str
    scope: list[str]
    original_loan_quota: int = 0
    status: str = VOUCHER_ACTIVE
    consumed_by_report_publish: bool = False
    consumption_event: str = ""
    # 核销台账：章节名 -> 已交付次数；原件 -> 已交接次数
    chapter_used: dict[str, int] = field(default_factory=dict)
    original_used: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "凭证编号": self.voucher_no,
            "报告编号": self.report_no,
            "借阅用途": self.purpose,
            "持有人": self.holder,
            "授权章节": list(self.scope),
            "原件外借额度": self.original_loan_quota,
            "状态": self.status,
            "报告发布已消费": self.consumed_by_report_publish,
            "消费环节": self.consumption_event,
            "章节核销台账": dict(self.chapter_used),
            "原件已交接次数": self.original_used,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PurposeVoucher":
        return cls(
            id=int(data["id"]),
            voucher_no=data["凭证编号"],
            report_no=data["报告编号"],
            purpose=data["借阅用途"],
            holder=data["持有人"],
            scope=list(data.get("授权章节", [])),
            original_loan_quota=int(data.get("原件外借额度", 0)),
            status=data.get("状态", VOUCHER_ACTIVE),
            consumed_by_report_publish=bool(data.get("报告发布已消费", False)),
            consumption_event=data.get("消费环节", ""),
            chapter_used=dict(data.get("章节核销台账", {})),
            original_used=int(data.get("原件已交接次数", 0)),
        )

    def ensure_active(self) -> None:
        if self.status != VOUCHER_ACTIVE:
            raise BorrowError(f"凭证 {self.voucher_no} 状态为{self.status}，不再受理新交付")

    def ensure_chapter_allowed(self, chapter: str) -> None:
        """章节查阅凭证的硬约束：未授权章节（如水文章）一律不得交付。"""
        if self.purpose != PURPOSE_CHAPTER_REVIEW:
            raise BorrowError(f"凭证 {self.voucher_no} 用途为{self.purpose}，不能用于章节查阅交付")
        if chapter not in self.scope:
            raise BorrowError(
                f"凭证 {self.voucher_no} 仅授权章节 {'、'.join(self.scope)}，"
                f"无权查阅「{chapter}」"
            )

    def ensure_original_allowed(self) -> None:
        """只准看章的人员不能凭同一凭证领走原件。"""
        if self.purpose != PURPOSE_ORIGINAL_LOAN:
            raise BorrowError(
                f"凭证 {self.voucher_no} 用途为{PURPOSE_CHAPTER_REVIEW}，"
                "只能现场查阅授权章节，不能领走盖章原件"
            )
        if self.original_used >= self.original_loan_quota:
            raise BorrowError(
                f"凭证 {self.voucher_no} 原件外借额度已用尽"
                f"（{self.original_used}/{self.original_loan_quota}）"
            )

    def check_chapter_quota(self, chapter: str) -> None:
        """生效交付范围之和不得超出有效授权：章节授权按一次计。"""
        if self.chapter_used.get(chapter, 0) >= 1:
            raise BorrowError(f"凭证 {self.voucher_no} 对章节「{chapter}」的授权已核销，不能重复交付")

    def write_off_chapter(self, chapter: str) -> None:
        self.chapter_used[chapter] = self.chapter_used.get(chapter, 0) + 1
        self._refresh_status()

    def write_off_original(self) -> None:
        self.original_used += 1
        self._refresh_status()

    def mark_consumed_by_publish(self, event_no: str) -> None:
        """勘察报告批准发布时消费借阅用途凭证。"""
        self.consumed_by_report_publish = True
        self.consumption_event = event_no
        # 已被报告发布环节消费的凭证不得再发起新借阅；已有交付的核销台账保留。
        self.status = VOUCHER_CONSUMED
        self._refresh_status()

    def _refresh_status(self) -> None:
        if self.status == VOUCHER_CONSUMED:
            return
        chapter_done = all(self.chapter_used.get(ch, 0) >= 1 for ch in self.scope)
        original_done = self.purpose == PURPOSE_ORIGINAL_LOAN and self.original_used >= self.original_loan_quota
        if (self.purpose == PURPOSE_CHAPTER_REVIEW and chapter_done) or original_done:
            self.status = VOUCHER_EXHAUSTED


# ---------------------------------------------------------------------------
# 报告原件台账：唯一盖章原件 + 副本认证状态
# ---------------------------------------------------------------------------

@dataclass
class ReportOriginal:
    """同一份报告的纸质载体台账。盖章原件全库唯一。"""

    id: int
    report_no: str
    original_no: str
    location_status: str = ORIGINAL_IN_CABINET
    # 当前取得原件交接资格的申请 id；在库且无待办交接时为 None
    holder_request_id: int | None = None
    certified_copies: list[str] = field(default_factory=list)
    uncertified_copies: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "报告编号": self.report_no,
            "原件编号": self.original_no,
            "原件状态": self.location_status,
            "持有申请": self.holder_request_id,
            "已认证副本": list(self.certified_copies),
            "未认证副本": list(self.uncertified_copies),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReportOriginal":
        return cls(
            id=int(data["id"]),
            report_no=data["报告编号"],
            original_no=data["原件编号"],
            location_status=data.get("原件状态", ORIGINAL_IN_CABINET),
            holder_request_id=data.get("持有申请"),
            certified_copies=list(data.get("已认证副本", [])),
            uncertified_copies=list(data.get("未认证副本", [])),
        )

    def is_in_cabinet(self) -> bool:
        return self.location_status == ORIGINAL_IN_CABINET and self.holder_request_id is None


# ---------------------------------------------------------------------------
# 借阅申请（聚合根）
# ---------------------------------------------------------------------------

@dataclass
class ChapterDelivery:
    """一次章节交付的实际证据：实际交付章节 + 实际使用的副本编号。"""

    chapter: str
    copy_no: str
    voucher_id: int

    def to_dict(self) -> dict[str, Any]:
        return {"章节": self.chapter, "副本编号": self.copy_no, "凭证id": self.voucher_id}


@dataclass
class BorrowRequest:
    """一份借阅申请，对应两个窗口各自受理的一笔业务。"""

    id: int
    request_no: str
    report_no: str
    voucher_id: int
    window: str
    applicant: str
    purpose: str
    requested_chapters: list[str]
    status: str = ST_REQUESTED
    # 原件交接证据
    original_no: str = ""
    original_handover_event: str = ""
    return_event: str = ""
    # 章节交付证据（实际交付章节/副本编号），中断重试时据此接回已办范围
    chapter_deliveries: list[ChapterDelivery] = field(default_factory=list)
    verification_certificate_no: str = ""
    close_event: str = ""
    reject_reason: str = ""
    # 已执行命令的幂等记录：命令类型 -> 事件编号
    applied_commands: dict[str, str] = field(default_factory=dict)
    # 等待回执：当另一个窗口取得原件交接资格时，说明本窗口要等到哪个业务环节
    waiting_until_stage: str = ""
    waiting_reason: str = ""

    # ----- 幂等 -----
    def already_applied(self, command: str) -> str | None:
        return self.applied_commands.get(command)

    def mark_applied(self, command: str, event_no: str) -> None:
        self.applied_commands[command] = event_no

    # ----- 章节交付范围 -----
    def delivered_chapters(self) -> set[str]:
        return {item.chapter for item in self.chapter_deliveries}

    def pending_chapters(self) -> list[str]:
        done = self.delivered_chapters()
        return [ch for ch in self.requested_chapters if ch not in done]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "申请编号": self.request_no,
            "报告编号": self.report_no,
            "凭证id": self.voucher_id,
            "受理窗口": self.window,
            "申请人": self.applicant,
            "借阅用途": self.purpose,
            "申请章节": list(self.requested_chapters),
            "状态": self.status,
            "原件编号": self.original_no,
            "原件交接事件": self.original_handover_event,
            "归还事件": self.return_event,
            "章节交付": [item.to_dict() for item in self.chapter_deliveries],
            "核验凭据编号": self.verification_certificate_no,
            "核销事件": self.close_event,
            "驳回原因": self.reject_reason,
            "已执行命令": dict(self.applied_commands),
            "等待环节": self.waiting_until_stage,
            "等待原因": self.waiting_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BorrowRequest":
        return cls(
            id=int(data["id"]),
            request_no=data["申请编号"],
            report_no=data["报告编号"],
            voucher_id=int(data["凭证id"]),
            window=data["受理窗口"],
            applicant=data["申请人"],
            purpose=data["借阅用途"],
            requested_chapters=list(data.get("申请章节", [])),
            status=data.get("状态", ST_REQUESTED),
            original_no=data.get("原件编号", ""),
            original_handover_event=data.get("原件交接事件", ""),
            return_event=data.get("归还事件", ""),
            chapter_deliveries=[ChapterDelivery(**{
                "chapter": item["章节"],
                "copy_no": item["副本编号"],
                "voucher_id": item["凭证id"],
            }) for item in data.get("章节交付", [])],
            verification_certificate_no=data.get("核验凭据编号", ""),
            close_event=data.get("核销事件", ""),
            reject_reason=data.get("驳回原因", ""),
            applied_commands=dict(data.get("已执行命令", {})),
            waiting_until_stage=data.get("等待环节", ""),
            waiting_reason=data.get("等待原因", ""),
        )
