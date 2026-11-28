"""报告借阅域测试：按用途授权凭证 + 双窗口并发受理的全部业务规则。

场景主角
--------
* 报告 BG-DEMO，盖章原件唯一编号 YJ-0001，在柜；已认证副本 FB-01，未认证副本 FB-02。
* 甲：持原件外借凭证 PZ-JIA，到 1 号窗口办原件外借。
* 乙：持章节查阅凭证 PZ-YI，只授权「第6章 承载力评价」（承载力章），
  到 2 号窗口现场核验承载力章；水文章「第7章 水文条件」未授权。
"""
from __future__ import annotations

import pytest

from app.borrowing import BorrowError, borrowing_repository, borrowing_service
from app.borrowing.models import (
    ORIGINAL_IN_CABINET,
    ORIGINAL_IN_REVIEW,
    ORIGINAL_ON_LOAN,
    ST_CLOSED,
    ST_ORIGINAL_HANDED,
    ST_ORIGINAL_WAIT,
    ST_REVIEW_COMPLETED,
    ST_RETURNED,
    VOUCHER_ACTIVE,
    VOUCHER_CONSUMED,
    VOUCHER_EXHAUSTED,
)

REPORT = "BG-DEMO"
ORIGINAL_NO = "YJ-0001"
COPY_CERTIFIED = "FB-01"
COPY_UNCERTIFIED = "FB-02"
BEARING_CHAPTER = "第6章 承载力评价"
HYDRO_CHAPTER = "第7章 水文条件"


@pytest.fixture()
def svc():
    """每个用例一份干净的借阅域数据；不触碰既有 18 个模块的种子表。"""
    borrowing_repository.reset()

    borrowing_service.register_original(
        report_no=REPORT, original_no=ORIGINAL_NO,
        certified_copies=[COPY_CERTIFIED], uncertified_copies=[COPY_UNCERTIFIED],
    )
    jia = borrowing_service.issue_voucher(
        report_no=REPORT, purpose="原件外借", holder="甲",
        original_loan_quota=1, voucher_no="PZ-JIA",
    )
    yi = borrowing_service.issue_voucher(
        report_no=REPORT, purpose="章节查阅", holder="乙",
        scope=[BEARING_CHAPTER], voucher_no="PZ-YI",
    )
    req_jia = borrowing_service.create_request(
        report_no=REPORT, voucher_id=jia["id"], window="1号窗口",
        applicant="甲", request_no="JY-JIA",
    )
    req_yi = borrowing_service.create_request(
        report_no=REPORT, voucher_id=yi["id"], window="2号窗口",
        applicant="乙", requested_chapters=[BEARING_CHAPTER], request_no="JY-YI",
    )
    yield borrowing_service, {
        "jia_voucher": jia["id"], "yi_voucher": yi["id"],
        "jia_request": req_jia["id"], "yi_request": req_yi["id"],
    }


# ---------------------------------------------------------------------------
# 授权入口
# ---------------------------------------------------------------------------

class TestVoucherAuthorization:
    def test_chapter_voucher_requires_scope(self, svc):
        service, _ = svc
        with pytest.raises(BorrowError):
            service.issue_voucher(report_no=REPORT, purpose="章节查阅", holder="丙", scope=[])

    def test_loan_voucher_requires_quota(self, svc):
        service, _ = svc
        with pytest.raises(BorrowError):
            service.issue_voucher(
                report_no=REPORT, purpose="原件外借", holder="丙", original_loan_quota=0)

    def test_original_register_is_unique_per_report(self, svc):
        service, _ = svc
        with pytest.raises(BorrowError):
            service.register_original(report_no=REPORT, original_no="YJ-DUP")


# ---------------------------------------------------------------------------
# 双窗口并发：唯一原件交接资格 + 等待回执
# ---------------------------------------------------------------------------

class TestDualWindowConcurrency:
    def test_only_one_window_gets_original_handover(self, svc):
        service, ids = svc
        r1 = service.accept_request(ids["jia_request"])
        r2 = service.accept_request(ids["yi_request"])

        assert r1["取得原件交接资格"] is True
        assert r1["申请状态"] == ST_ORIGINAL_HANDED
        # 第二个窗口拿不到原件，回执必须说明等到哪个业务环节
        assert r2["取得原件交接资格"] is False
        assert r2["申请状态"] == ST_ORIGINAL_WAIT
        assert "原件归还回库环节" in r2["等待环节"]
        assert ORIGINAL_NO in r2["回执说明"]

        original = service._get_original(REPORT)
        assert original.location_status == ORIGINAL_ON_LOAN
        assert original.holder_request_id == ids["jia_request"]

    def test_reverse_order_yi_can_win_single_handover(self, svc):
        """受理次序决定资格：乙先到则乙取得现场核验交接，甲等待。"""
        service, ids = svc
        r_yi = service.accept_request(ids["yi_request"])
        r_jia = service.accept_request(ids["jia_request"])

        assert r_yi["取得原件交接资格"] is True
        original = service._get_original(REPORT)
        assert original.location_status == ORIGINAL_IN_REVIEW
        assert original.holder_request_id == ids["yi_request"]
        assert r_jia["申请状态"] == ST_ORIGINAL_WAIT

    def test_original_cannot_be_double_allocated(self, svc):
        service, ids = svc
        service.accept_request(ids["jia_request"])
        service.accept_request(ids["yi_request"])
        # 已借原件不能对另一个申请并行再分配
        original = service._get_original(REPORT)
        holders = [r["持有申请"] for r in service.list_originals()]
        assert holders == [ids["jia_request"]]
        assert original.is_in_cabinet() is False

    def test_dropped_response_resend_is_idempotent(self, svc):
        """丢弃其中一个响应后重送：同一窗口不能二次取得交接资格。"""
        service, ids = svc
        first = service.accept_request(ids["jia_request"])
        # 网络丢响应，窗口重发同一受理命令
        resent = service.accept_request(ids["jia_request"])

        assert resent["幂等重放"] is True
        assert resent["事件编号"] == first["事件编号"]
        # 事件流里只有一次取得资格事件
        handover_events = [
            e for e in service.list_events() if e["事件类型"] == "窗口受理-取得原件交接资格"]
        assert len(handover_events) == 1

    def test_waiting_window_cannot_finish_while_original_held(self, svc):
        """另一窗口当前能否办完手上的手续：等待方在原件回库前办不完。"""
        service, ids = svc
        service.accept_request(ids["jia_request"])
        wait_receipt = service.accept_request(ids["yi_request"])
        assert wait_receipt["取得原件交接资格"] is False

        # 乙尝试直接交付章节也被挡住：原件在甲手上、且只认证的是副本 FB-01
        with pytest.raises(BorrowError):
            service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)
        resume = service.resume_request(ids["yi_request"])
        assert any("原件归还回库环节" in a for a in resume["可继续动作"])


# ---------------------------------------------------------------------------
# 用途硬约束：看章的人不能拿原件、不能取水文章
# ---------------------------------------------------------------------------

class TestPurposeRestrictions:
    def test_chapter_voucher_cannot_take_original(self, svc):
        service, ids = svc
        voucher = service._get_voucher(ids["yi_voucher"])
        with pytest.raises(BorrowError):
            voucher.ensure_original_allowed()

    def test_unauthorized_chapter_rejected(self, svc):
        service, ids = svc
        # 乙的凭证只授权承载力章，取水文章必须被拒
        with pytest.raises(BorrowError):
            service.create_request(
                report_no=REPORT, voucher_id=ids["yi_voucher"], window="2号窗口",
                applicant="乙", requested_chapters=[HYDRO_CHAPTER])

    def test_uncertified_copy_not_deliverable(self, svc):
        service, ids = svc
        service.accept_request(ids["yi_request"])
        with pytest.raises(BorrowError, match="尚未认证"):
            service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_UNCERTIFIED)

    def test_actual_delivery_evidence_recorded(self, svc):
        """本次借阅必须留实际交付章节或原件编号。"""
        service, ids = svc
        service.accept_request(ids["jia_request"])
        req = service._get_request(ids["jia_request"])
        assert req.original_no == ORIGINAL_NO
        assert req.original_handover_event

        service.accept_request(ids["yi_request"])  # 乙等待，无交付证据
        yi = service._get_request(ids["yi_request"])
        assert yi.original_no == ""


# ---------------------------------------------------------------------------
# 乙的完整现场核验链路：核验凭据只覆盖承载力章，随后释放原件
# ---------------------------------------------------------------------------

class TestVerificationFlow:
    def _yi_wins_and_verifies(self, service, ids):
        service.accept_request(ids["yi_request"])
        delivery = service.deliver_chapter(
            ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)
        cert = service.complete_verification(ids["yi_request"], "HY-0001")
        return delivery, cert

    def test_verification_certificate_only_for_bearing_chapter(self, svc):
        service, ids = svc
        _, cert = self._yi_wins_and_verifies(service, ids)
        req = service._get_request(ids["yi_request"])
        assert req.status == ST_REVIEW_COMPLETED
        assert req.verification_certificate_no == "HY-0001"
        assert req.delivered_chapters() == {BEARING_CHAPTER}
        assert cert["certificate"] == "HY-0001"
        # 核验完成，原件回柜
        original = service._get_original(REPORT)
        assert original.location_status == ORIGINAL_IN_CABINET
        assert original.holder_request_id is None

    def test_verification_releases_original_for_waiting_window(self, svc):
        """乙办妥后，甲的等待在原件回库环节解除，可接手一次原件。"""
        service, ids = svc
        service.accept_request(ids["yi_request"])
        jia_wait = service.accept_request(ids["jia_request"])
        assert jia_wait["申请状态"] == ST_ORIGINAL_WAIT

        service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)
        service.complete_verification(ids["yi_request"], "HY-0001")

        # 原件回库，甲重新受理即可取得唯一交接资格
        jia_again = service.accept_request(ids["jia_request"])
        assert jia_again["取得原件交接资格"] is True
        assert service._get_original(REPORT).location_status == ORIGINAL_ON_LOAN

    def test_chapter_delivery_idempotent_and_no_quota_overflow(self, svc):
        service, ids = svc
        service.accept_request(ids["yi_request"])
        first = service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)
        replay = service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)
        assert replay["幂等重放"] is True
        assert replay["事件编号"] == first["事件编号"]
        voucher = service._get_voucher(ids["yi_voucher"])
        assert voucher.chapter_used == {BEARING_CHAPTER: 1}


# ---------------------------------------------------------------------------
# 甲的外借链路：归还 + 归档按原件实际交接核销
# ---------------------------------------------------------------------------

class TestLoanAndArchive:
    def test_return_and_archive_loan(self, svc):
        service, ids = svc
        service.accept_request(ids["jia_request"])
        service.accept_request(ids["yi_request"])  # 乙等待

        ret = service.return_original(ids["jia_request"])
        assert ret["returned"] == ORIGINAL_NO
        req = service._get_request(ids["jia_request"])
        assert req.status == ST_RETURNED

        archive = service.archive_borrow_registration(ids["jia_request"])
        assert archive["ok"] is True
        req = service._get_request(ids["jia_request"])
        assert req.status == ST_CLOSED
        voucher = service._get_voucher(ids["jia_voucher"])
        assert voucher.original_used == 1
        assert voucher.status == VOUCHER_EXHAUSTED

    def test_cannot_archive_loan_before_return(self, svc):
        service, ids = svc
        service.accept_request(ids["jia_request"])
        with pytest.raises(BorrowError, match="尚未归还"):
            service.archive_borrow_registration(ids["jia_request"])

    def test_archive_chapter_request_writes_off_by_verification_consumption(self, svc):
        service, ids = svc
        service.accept_request(ids["yi_request"])
        service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)
        service.complete_verification(ids["yi_request"], "HY-0001")
        service.archive_borrow_registration(ids["yi_request"])

        req = service._get_request(ids["yi_request"])
        assert req.status == ST_CLOSED
        voucher = service._get_voucher(ids["yi_voucher"])
        assert voucher.chapter_used == {BEARING_CHAPTER: 1}
        assert voucher.status == VOUCHER_EXHAUSTED

    def test_archive_idempotent(self, svc):
        service, ids = svc
        service.accept_request(ids["jia_request"])
        service.return_original(ids["jia_request"])
        first = service.archive_borrow_registration(ids["jia_request"])
        replay = service.archive_borrow_registration(ids["jia_request"])
        assert replay["幂等重放"] is True
        assert replay["事件编号"] == first["事件编号"]


# ---------------------------------------------------------------------------
# 交付中断重试：接回已办范围，章节抄送不能升级成原件借出
# ---------------------------------------------------------------------------

class TestResumeAfterInterruption:
    def test_resume_keeps_delivered_scope(self, svc):
        service, ids = svc
        service.accept_request(ids["yi_request"])
        service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)

        resume = service.resume_request(ids["yi_request"])
        assert resume["已交付章节"][0]["章节"] == BEARING_CHAPTER
        assert resume["已交付章节"][0]["副本编号"] == COPY_CERTIFIED
        assert any("complete_verification" in a for a in resume["可继续动作"])

    def test_retry_cannot_upgrade_chapter_review_to_loan(self, svc):
        """重试接回的仍是章节查阅申请，任何环节都拿不到外借资格。"""
        service, ids = svc
        service.accept_request(ids["yi_request"])
        service.deliver_chapter(ids["yi_request"], BEARING_CHAPTER, COPY_CERTIFIED)
        # 中断后重放受理：仍是同一申请、同一用途，不会二次交接也不会变成外借
        replay = service.accept_request(ids["yi_request"])
        assert replay["幂等重放"] is True
        req = service._get_request(ids["yi_request"])
        assert req.purpose == "章节查阅"
        with pytest.raises(BorrowError):
            service.return_original(ids["yi_request"])


# ---------------------------------------------------------------------------
# 报告批准发布消费借阅用途凭证
# ---------------------------------------------------------------------------

class TestPublishConsumption:
    def test_publish_consumes_active_vouchers(self, svc):
        service, ids = svc
        result = service.consume_vouchers_on_publish(REPORT)
        assert set(result["已消费凭证"]) == {"PZ-JIA", "PZ-YI"}
        assert service._get_voucher(ids["jia_voucher"]).status == VOUCHER_CONSUMED
        assert service._get_voucher(ids["yi_voucher"]).consumed_by_report_publish is True

    def test_consumed_voucher_rejects_new_request(self, svc):
        service, ids = svc
        service.consume_vouchers_on_publish(REPORT)
        with pytest.raises(BorrowError):
            service.create_request(
                report_no=REPORT, voucher_id=ids["jia_voucher"],
                window="3号窗口", applicant="丁")

    def test_survey_report_publish_action_consumes_vouchers(self, svc):
        """走勘察报告模块的「批准发布」动作同样触发凭证消费。"""
        service, ids = svc
        from app.services import service_for

        report_svc = service_for("survey_report")
        # seed 里 id=2 的报告 BG-PROJ-0003 已是已发布；用本域报告新建一条模块记录
        entry, missing = report_svc.create_entry({
            "报告编号": REPORT, "所属项目": "PROJ-X", "报告章节": "完整报告",
        })
        assert not missing
        report_svc.run_action(entry["id"], "提交校核")
        report_svc.run_action(entry["id"], "审定通过")
        _, message = report_svc.run_action(entry["id"], "批准发布")
        assert "PZ-JIA" in message and "PZ-YI" in message
        assert service._get_voucher(ids["jia_voucher"]).status == VOUCHER_CONSUMED
