"""为独立 Harness 实验核对最终采用的完整证据回执。"""

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from pydantic import ValidationError

from app.core.logging import log_event
from app.db.models import AnswerReference, QAAnswer, WorkingCopy, Workspace
from app.modules.agent.evolution_policy import choose_flow_action, choose_prior_answer, policy_enabled
from app.modules.evidence_answer.requirement_report import RequirementReport
from app.modules.file_lifecycle.shared_workspace import SHARED_WORKSPACE_SYSTEM_KEY


def _located_references(output):
    """仅使用已校验的当前工作副本引用，源侧修订留在默认回执路径。"""
    return {
        (item["document_id"], item["document_version_id"], item["working_copy_id"])
        for item in output.get("references", [])
        if item.get("availability") == "AVAILABLE"
        and all(item.get(key) for key in ("document_id", "document_version_id", "working_copy_id"))
        and any(span.get("quote") and (span.get("page_number") or span.get("sheet_name") or span.get("cell_range"))
                for span in item.get("evidence_items", []))
    }


def grounded_document_ids(output):
    """返回有当前工作副本及可定位引用的文件，供同轮规划复核范围。"""
    return {item[0] for item in _located_references(output)}


def validate_current_delivery(db, state, output):
    """用当前会话的 QAAnswer 引用核对工作副本，拒绝过期或不同任务的答案。"""
    expected = _located_references(output)
    if not expected:
        return False
    try:
        with db.no_autoflush:
            connection = db.connection()
            with connection.begin_nested():
                rows = connection.execute(
                    select(AnswerReference.document_id, AnswerReference.document_version_id, AnswerReference.working_copy_id)
                    .join(QAAnswer, QAAnswer.id == AnswerReference.qa_answer_id)
                    .join(WorkingCopy, WorkingCopy.id == AnswerReference.working_copy_id)
                    .join(Workspace, Workspace.id == WorkingCopy.workspace_id)
                    .where(
                        QAAnswer.id == output["answer_id"], QAAnswer.agent_run_id == state["agent_run_id"],
                        QAAnswer.user_id == state["user_id"], QAAnswer.conversation_id == state["conversation_id"],
                        Workspace.system_key == SHARED_WORKSPACE_SYSTEM_KEY,
                        WorkingCopy.status == "ACTIVE", WorkingCopy.document_id == AnswerReference.document_id,
                        WorkingCopy.current_version_id == AnswerReference.document_version_id,
                    )
                ).all()
                total = connection.execute(select(AnswerReference.id).where(
                    AnswerReference.qa_answer_id == output["answer_id"],
                )).all()
        return len(total) == len(rows) and {tuple(row) for row in rows} == expected
    except SQLAlchemyError:
        # 附加复核不可用时沿用原交付逻辑，避免破坏主事务。
        return False


def _confirmed_missing(output):
    """只读取通过现有报告 schema 的确认缺失标签。"""
    try:
        return set(RequirementReport.model_validate(output.get("requirement_report")).missing_requirements())
    except ValidationError:
        return set()


def _can_prefer_confirmed_missing(prior, latest):
    """只有后续核查仍判同一要点无支持，才可选择先前带确认缺失的整份回执。"""
    try:
        report = RequirementReport.model_validate(latest.get("requirement_report"))
    except ValidationError:
        return False
    if report.status not in {"COMPLETED", "PARTIAL"}:
        return False
    earlier, current = _confirmed_missing(prior), set(report.missing_requirements())
    still_unsupported = {item.text.strip() for item in report.requirements if item.status == "UNSUPPORTED"}
    return current < earlier <= still_unsupported


def select_grounded_delivery(state, validate_current):
    """复用同一目标与文件范围中已核实的回答；有真实文件歧义时保留选择卡。"""
    invocations = state.get("tool_invocations", [])
    if (
        validate_current is None or len(invocations) < 2
        or state.get("waiting_for_confirmation") or state.get("operation_plan_id")
        or state.get("async_job_ids")
        or any(invocation.get("tool_name") not in {"hybrid-search", "evidence-answer", "intent-summary"}
               for invocation in invocations)
    ):
        return None
    evidence = [item for item in invocations if item.get("tool_name") == "evidence-answer"]
    if len(evidence) < 2:
        return None
    latest = evidence[-1]["output_json"]
    latest_input = evidence[-1]["input_json"]
    scope = set(latest_input.get("document_ids") or [])
    error = latest.get("error")
    if (
        not scope or latest.get("kind") not in {"evidence_answer", "file_selection"}
        or latest.get("field_table") is not None or latest_input.get("response_format", "TEXT") != "TEXT"
        or isinstance(error, dict) and error.get("code") in {"SOURCE_CHANGED", "INVALID_DOCUMENT_SELECTION"}
        or any(item["output_json"].get("kind") in {"trash_restore_selection", "filesystem_job"}
               or item["output_json"].get("status") in {"WAITING_FOR_CONFIRMATION", "WAITING_FOR_ASYNC_JOB"}
               or item["output_json"].get("search_clarification") or item.get("operation_plan_id")
               for item in invocations)
    ):
        return None
    locked = {item.get("document_id") for item in state.get("attachments", []) if item.get("document_id")}
    explicit_scope_locked = bool(locked) and scope == locked
    if latest.get("kind") == "file_selection":
        choices = {item.get("document_id") for item in latest.get("choices", [])}
        if not choices or scope != locked or not choices <= locked:
            return None
    latest_coverage = len(grounded_document_ids(latest))
    original_question = str(state.get("message") or "").strip()
    latest_question = str(latest_input.get("question") or "").strip()
    candidates = []
    for invocation in reversed(evidence[:-1]):
        prior, manual_input = invocation["output_json"], invocation["input_json"]
        if (
            not invocation.get("id") or set(manual_input.get("document_ids") or []) != scope
            or manual_input.get("answer_mode") != latest_input.get("answer_mode")
            or manual_input.get("response_format", "TEXT") != "TEXT"
            or prior.get("kind") != "evidence_answer" or prior.get("status") not in {"COMPLETED", "PARTIAL"}
            or prior.get("ok") is not True or not prior.get("answer_id") or not prior.get("answer")
            or prior.get("field_table") is not None
        ):
            continue
        prior_question = str(manual_input.get("question") or "").strip()
        same_tool_question = bool(prior_question) and prior_question == latest_question
        legacy_eligible = same_tool_question or bool(prior_question and prior_question == original_question)
        # 只有用户附件锁定了整个同轮任务，才可归并 Planner 的两次改写为同一目标。
        if not legacy_eligible and not (explicit_scope_locked and prior.get("status") == "PARTIAL"):
            continue
        sources = grounded_document_ids(prior)
        if not sources or not sources <= scope:
            continue
        partial_with_choice = latest.get("kind") == "file_selection" and sources < locked
        if partial_with_choice and not (policy_enabled("retain_locked_partial") and prior.get("status") == "PARTIAL"):
            continue
        coverage, complete = len(sources), prior.get("status") == "COMPLETED"
        missing_review = (policy_enabled("prefer_confirmed_missing") and latest.get("kind") != "file_selection"
                          and (explicit_scope_locked or legacy_eligible) and sources == scope
                          and _can_prefer_confirmed_missing(prior, latest))
        if not missing_review and (coverage, complete) <= (latest_coverage, latest.get("status") == "COMPLETED"):
            continue
        candidates.append((coverage, complete, invocation, same_tool_question, legacy_eligible, partial_with_choice, missing_review))
    for coverage, _complete, invocation, same_tool_question, legacy_eligible, partial_with_choice, missing_review in sorted(
        candidates, key=lambda item: item[:2], reverse=True,
    ):
        prior = invocation["output_json"]
        if not validate_current(state, prior):
            continue
        if partial_with_choice:
            if choose_flow_action("retain_locked_partial", {"requested_documents": len(scope),
                    "prior_cited_documents": coverage, "same_tool_question": same_tool_question}):
                log_event("harness.runtime_policy.applied", status="COMPLETED", retained_locked_partial=True)
                return invocation
            continue
        if missing_review and choose_flow_action("prefer_confirmed_missing", {"requested_documents": len(scope),
                "prior_confirmed_missing": len(_confirmed_missing(prior)),
                "latest_confirmed_missing": len(_confirmed_missing(latest))}):
            log_event("harness.runtime_policy.applied", status="COMPLETED", preferred_confirmed_missing=True)
            return invocation
        if (coverage, _complete) > (latest_coverage, latest.get("status") == "COMPLETED") and choose_prior_answer(
            latest=latest, prior=prior, latest_coverage=latest_coverage, prior_coverage=coverage,
            same_tool_question=same_tool_question, explicit_scope_locked=explicit_scope_locked,
            legacy_eligible=legacy_eligible,
        ):
            return invocation
    return None
