"""报告借阅域 HTTP 接口端到端测试。

覆盖题目主线：原件在库时两个窗口同时送交甲的外借手续和乙的现场核验手续，
两个申请均符合本班受理条件；丢弃其中一个响应后重送，验证哪个窗口有权接手
一次原件，以及另一窗口当前能否办完手上的手续。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.borrowing import borrowing_repository
from app.main import app

client = TestClient(app)

REPORT = "BG-E2E"
ORIGINAL_NO = "YJ-E2E-01"
COPY = "FB-E2E-01"
BEARING = "第6章 承载力评价"
HYDRO = "第7章 水文条件"


def _setup() -> tuple[int, int]:
    borrowing_repository.reset()
    client.post("/api/borrowing/originals", json={
        "报告编号": REPORT, "原件编号": ORIGINAL_NO,
        "已认证副本": [COPY], "未认证副本": ["FB-E2E-02"],
    })
    jia = client.post("/api/borrowing/vouchers", json={
        "报告编号": REPORT, "借阅用途": "原件外借", "持有人": "甲",
        "原件外借额度": 1, "凭证编号": "PZ-E2E-JIA",
    }).json()["data"]
    yi = client.post("/api/borrowing/vouchers", json={
        "报告编号": REPORT, "借阅用途": "章节查阅", "持有人": "乙",
        "授权章节": [BEARING], "凭证编号": "PZ-E2E-YI",
    }).json()["data"]
    req_jia = client.post("/api/borrowing/requests", json={
        "报告编号": REPORT, "凭证id": jia["id"], "受理窗口": "1号窗口",
        "申请人": "甲", "申请编号": "JY-E2E-JIA",
    }).json()["data"]
    req_yi = client.post("/api/borrowing/requests", json={
        "报告编号": REPORT, "凭证id": yi["id"], "受理窗口": "2号窗口",
        "申请人": "乙", "申请章节": [BEARING], "申请编号": "JY-E2E-YI",
    }).json()["data"]
    return req_jia["id"], req_yi["id"]


class TestBorrowingHttpFlow:
    def test_dual_window_single_handover_and_waiting_receipt(self):
        jia_id, yi_id = _setup()
        # 两个窗口同时提交受理（顺序即请求到达次序）
        r_jia = client.post(f"/api/borrowing/requests/{jia_id}/accept").json()["data"]
        r_yi = client.post(f"/api/borrowing/requests/{yi_id}/accept").json()["data"]

        assert r_jia["取得原件交接资格"] is True
        assert r_jia["受理窗口"] == "1号窗口"
        assert r_yi["取得原件交接资格"] is False
        assert r_yi["申请状态"] == "待原件回库"
        assert "原件归还回库环节" in r_yi["等待环节"]

        # 原件台账显示唯一持有申请
        originals = client.get("/api/borrowing/originals").json()["data"]["items"]
        assert originals[0]["持有申请"] == jia_id
        assert originals[0]["原件状态"] == "外借中"

    def test_dropped_response_resend_does_not_double_handover(self):
        jia_id, _ = _setup()
        first = client.post(f"/api/borrowing/requests/{jia_id}/accept").json()["data"]
        resent = client.post(f"/api/borrowing/requests/{jia_id}/accept").json()["data"]
        assert resent["幂等重放"] is True
        assert resent["事件编号"] == first["事件编号"]
        events = client.get("/api/borrowing/events").json()["data"]["items"]
        handovers = [e for e in events if e["事件类型"] == "窗口受理-取得原件交接资格"]
        assert len(handovers) == 1

    def test_waiting_window_blocked_then_unblocked_after_verification(self):
        jia_id, yi_id = _setup()
        # 乙先到取得核验交接，甲等待
        client.post(f"/api/borrowing/requests/{yi_id}/accept")
        jia_wait = client.post(f"/api/borrowing/requests/{jia_id}/accept").json()["data"]
        assert jia_wait["取得原件交接资格"] is False

        # 甲当前办不完：对等待申请做任何动作都会被业务拒绝
        blocked = client.post(f"/api/borrowing/requests/{jia_id}/return")
        assert blocked.json()["ok"] is False

        # 乙完成承载力章核验，只拿到核验凭据
        client.post(f"/api/borrowing/requests/{yi_id}/chapters",
                    json={"章节": BEARING, "副本编号": COPY})
        cert = client.post(f"/api/borrowing/requests/{yi_id}/verification",
                           json={"核验凭据编号": "HY-E2E-01"}).json()["data"]
        assert cert["certificate"] == "HY-E2E-01"

        # 原件回库，甲重新受理取得唯一交接资格
        jia_again = client.post(f"/api/borrowing/requests/{jia_id}/accept").json()["data"]
        assert jia_again["取得原件交接资格"] is True
        assert jia_again["幂等重放"] is False

    def test_purpose_guards_over_http(self):
        jia_id, yi_id = _setup()
        client.post(f"/api/borrowing/requests/{jia_id}/accept")
        client.post(f"/api/borrowing/requests/{yi_id}/accept")  # 乙等待

        # 只准看承载力章：不能取水文章（申请登记即被拒）
        yi_voucher = client.get(
            "/api/borrowing/vouchers", params={"report_no": REPORT}).json()["data"]["items"]
        yi_voucher_id = next(v["id"] for v in yi_voucher if v["凭证编号"] == "PZ-E2E-YI")
        hydro = client.post("/api/borrowing/requests", json={
            "报告编号": REPORT, "凭证id": yi_voucher_id, "受理窗口": "2号窗口",
            "申请人": "乙", "申请章节": [HYDRO],
        })
        assert hydro.json()["ok"] is False
        assert "无权查阅" in hydro.json()["message"]

        # 等待中的乙无法办理章节交付
        deliver = client.post(f"/api/borrowing/requests/{yi_id}/chapters",
                              json={"章节": BEARING, "副本编号": COPY})
        assert deliver.json()["ok"] is False
        assert "原件归还回库环节" in deliver.json()["message"]

    def test_publish_consume_endpoint_and_resume(self):
        jia_id, yi_id = _setup()
        consumed = client.post("/api/borrowing/publish/consume",
                               json={"报告编号": REPORT}).json()["data"]
        assert set(consumed["已消费凭证"]) == {"PZ-E2E-JIA", "PZ-E2E-YI"}

        resume = client.get(f"/api/borrowing/requests/{yi_id}/resume").json()["data"]
        assert resume["申请编号"] == "JY-E2E-YI"
        assert "可继续动作" in resume
