"""勘察报告领域服务"""
from __future__ import annotations

from app.services.base import BaseModuleService


class SurveyReportService(BaseModuleService):
    MODULE = "survey_report"
    ENTITY = "报告编制"
    LIST_FIELDS = ["报告编号", "所属项目", "报告章节", "编写人", "校核人", "审定人", "报告状态", "备注说明"]
    REQUIRED_FIELDS = ["报告编号", "所属项目", "报告章节"]
    STATUS_ORDER = ["编写中", "待校核", "待审定", "已发布"]
    ACTION_RULES = {"提交校核": "待校核", "审定通过": "待审定", "批准发布": "已发布"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict | None, str]:
        entry, message = super().run_action(entry_id, action)
        if entry is None:
            return entry, message
        # 勘察报告办理批准发布时，消费该报告项下仍有效的借阅用途凭证。
        if action == "批准发布":
            from app.borrowing import borrowing_service

            report_no = str(entry.get("报告编号", ""))
            result = borrowing_service.consume_vouchers_on_publish(report_no)
            if result["已消费凭证"]:
                message += f"，并消费借阅用途凭证：{'、'.join(result['已消费凭证'])}"
        return entry, message
