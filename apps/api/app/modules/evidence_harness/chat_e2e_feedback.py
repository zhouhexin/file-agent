"""把封存的真实聊天评分和运行诊断投影成建议器可读的开发反馈。"""

from collections import Counter
import json
import re

from pydantic import ValidationError

from app.modules.evidence_harness.chat_e2e_scoring import Dataset, grade
from app.modules.llm.diagnostics import SafeErrorDiagnostic


_CODE = re.compile(r"(?:[A-Z][A-Z0-9_]{0,79}|[A-Z][a-zA-Z0-9]{0,45}(?:Error|Exception|Timeout))\Z")
_EVENT = re.compile(r"[a-z][a-z0-9_.]{0,100}\Z")
_EVENT_PREFIXES = ("agent.", "tool.", "retrieval.", "llm.", "chat.llm.", "evidence_answer.", "evidence_evaluation.")
_REJECT_STATUSES = {"PARTIAL", "DEGRADED", "FAILED", "EVALUATION_FAILED", "NOT_EVALUATED", "REJECTED"}
_STAGE_EVENTS = {
    "agent.planning.final_tool_plan", "agent.planning.llm_intent",
    "retrieval.request.completed", "evidence_answer.retrieval_completed",
    "evidence_answer.package_built", "evidence_evaluation.shadow",
    "evidence_answer.claims_validated", "evidence_answer.support_repair",
}
_TOOLS = {"hybrid-search", "evidence-answer", "intent-summary"}
_NODES = {"planning", "tool_dispatch", "observe_tool_result", "response", "collect_context",
          "build_catalog_snapshot", "record_capability_suggestions", "chat_intake", "async_job_wait",
          "evidence_or_change", "clarification_response", "direct_response"}
_RULES = ("stopped_replan", "retried_same_scope", "verification_sent", "memory_sent",
          "routed_matched_documents", "retried_explicit_source", "retained_grounded_answer",
          "retried_incomplete_search", "retained_partial_answer", "preserved_read_scope",
          "preserved_selected_scope", "retained_locked_partial", "requeried_source_anchors", "recovered_source_search",
          "review_source_coverage", "review_missing_points", "preferred_confirmed_missing")


def _code(value):
    """只保留结构化状态和错误码。"""
    return value if isinstance(value, str) and _CODE.fullmatch(value) else None


def safe_codes(values):
    """去掉空值与重复，保留已记录的稳定码。"""
    return sorted({code for value in values if (code := _code(value))})


def _diagnostic(raw):
    """复用模型诊断 schema，丢弃自由异常文本和响应内容。"""
    if not isinstance(raw, dict):
        return None
    data = {key: raw[key] for key in SafeErrorDiagnostic.model_fields if key in raw}
    if isinstance(data.get("response_shape"), dict):
        data["response_shape"] = {key: value for key, value in data["response_shape"].items() if key != "summary"}
    try:
        diagnostic = SafeErrorDiagnostic.model_validate(data)
    except ValidationError:
        return None
    return diagnostic.model_dump(exclude_none=True)


def project_tool_failure(tool, status, error_code):
    """记录派发失败，包括工具实际运行前被拦截的重复调用及参数错误。"""
    error_code = _code(error_code)
    if not error_code and status not in {"FAILED", "REJECTED", "BLOCKED"}:
        return None
    return {"tool": tool if tool in _TOOLS else "OTHER", "status": _code(status) or "UNKNOWN",
            "error_code": error_code}


def _event_feedback(events):
    """缩并相同事件并保留次数，包含搜索、工具、评估和回答校验的实际诊断。"""
    counts, sequence = Counter(), {}
    rule_effects = dict.fromkeys(_RULES, 0)
    scope_losses = []
    scoped_documents, accepted_claims = None, 0
    for event in events:
        name = event["event"]
        if name == "tool.invoke.started":
            summary = event.get("input_summary")
            if event.get("tool_name") == "evidence-answer" and isinstance(summary, dict):
                ids = summary.get("document_ids", [])
                next_count = len(ids) if isinstance(ids, list) else None
                if scoped_documents and accepted_claims and next_count == 0:
                    scope_losses.append({"prior_bound_files": scoped_documents, "next_bound_files": next_count,
                                         "prior_accepted_claims": accepted_claims})
                scoped_documents = next_count
            else:
                scoped_documents = None
            accepted_claims = 0
        elif name == "evidence_answer.claims_validated" and scoped_documents:
            claims = event.get("accepted_claim_count")
            if type(claims) is int:
                accepted_claims = max(accepted_claims, claims)
        if name == "harness.runtime_policy.applied":
            for key in rule_effects:
                rule_effects[key] += int(event.get(key) is True)
            continue
        if not (_EVENT.fullmatch(name) and name.startswith(_EVENT_PREFIXES)):
            continue
        status = _code(event.get("status"))
        errors = safe_codes([event.get("error_code"), event.get("cause_code"), *(event.get("error_codes") or [])])
        phrase_filtered_all = (name == "retrieval.phrase_strategy.phrase_completed"
                               and type(event.get("raw_result_count")) is int and event["raw_result_count"] > 0
                               and event.get("accepted_result_count") == 0)
        if name not in _STAGE_EVENTS and not phrase_filtered_all and not errors and status not in _REJECT_STATUSES:
            continue

        item = {"event": name}
        if status:
            item["status"] = status
        if errors:
            item["error_codes"] = errors
        if event.get("node") in _NODES:
            item["node"] = event["node"]
        if event.get("tool_name") in _TOOLS:
            item["tool"] = event["tool_name"]
        for key in ("intent", "decision_type", "version_status", "semantic_status"):
            if value := _code(event.get(key)):
                item[key] = value
        for key in ("document_count", "evidence_count", "result_count", "accepted_claim_count"):
            value = event.get(key)
            if type(value) is int and value >= 0:
                item[key] = value
        if phrase_filtered_all:
            item.update(raw_result_count=event["raw_result_count"], accepted_result_count=0)
        if name == "retrieval.completeness.assessed":
            for key in ("eligible_file_count", "ready_file_count", "failed_file_count", "pending_file_count"):
                value = event.get(key)
                if type(value) is int and value >= 0:
                    item[key] = value
        for key in ("issue_types", "limitation_codes"):
            if codes := safe_codes(event.get(key) or []):
                item[key] = codes
        if name == "evidence_evaluation.shadow":
            if codes := safe_codes(issue.get("reason_code") for issue in event.get("issues", []) if isinstance(issue, dict)):
                item["issue_reason_codes"] = codes
        rejections = {code: count for key, count in (event.get("rejection_reason_counts") or {}).items()
                      if (code := _code(key)) and type(count) is int and count > 0}
        if rejections:
            item["claim_rejections"] = rejections
        details = [detail for raw in [event.get("llm_diagnostic"), *(event.get("error_details") or [])]
                   if (detail := _diagnostic(raw))]
        if details:
            item["model_errors"] = details
        key = json.dumps(item, sort_keys=True)
        counts[key] += 1
        sequence.setdefault(key, item)
    return rule_effects, [item | ({"occurrences": counts[key]} if counts[key] > 1 else {})
                          for key, item in sequence.items()], scope_losses


def build_feedback(output, report, *, read_record):
    """为已核验的开发集重建逐条诊断，评分保持事务独立且保留题不进入建议侧。"""
    if report["split"] != "DEVELOPMENT":
        raise ValueError("RUNTIME_EVOLUTION_DEVELOPMENT_FEEDBACK_REQUIRED")
    dataset = Dataset.model_validate(read_record(output / "dataset.json"))
    if dataset.split != "DEVELOPMENT":
        raise ValueError("RUNTIME_EVOLUTION_DEVELOPMENT_FEEDBACK_REQUIRED")
    meta = read_record(output / "experiment.json")
    cases = {case.case_id: case for case in dataset.cases}
    feedback = []
    for row in report["rows"]:
        case = cases[row["case_id"]]
        slot = f'{row["repetition"]:02d}-{case.case_id}-{row["arm"]}'
        trial = read_record(output / "trials" / f"{slot}.json")
        result = {key: row[key] for key in ("case_id", "arm", "repetition", "grade", "issues", "response_type",
                  "expected_documents_matched", "grounded_answer_visible", "facts_satisfied", "facts_expected", "duration_ms")}
        result["expected_kind"] = case.expected_kind
        result["tools"] = [tool if tool in _TOOLS else "OTHER" for tool in row["tools"]]
        result["planner_fallbacks"] = row["planner_fallbacks"]
        if failures := (trial.get("audit") or {}).get("tool_failures"):
            result["tool_failures"] = [projected for item in failures if (projected := project_tool_failure(
                item["tool"], item["status"], item["error_code"],
            )) is not None]
        if blocked_tools := (trial.get("audit") or {}).get("blocked_tools"):
            result["blocked_tool_count"] = len(blocked_tools)
            result["blocked_tools"] = sorted({name for name in blocked_tools
                                               if isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,49}", name)})
        if runtime_errors := safe_codes((trial.get("audit") or {}).get("runtime_errors") or []):
            result["runtime_errors"] = runtime_errors
        if worker_error := _code(trial.get("error_type")):
            result["worker_error"] = worker_error
        score_details = {}
        grade(case, trial, meta["document_versions"], diagnostics=score_details)
        result.update(score_details)
        paths = sorted((output / "logs" / slot).glob("file-agent-*.log"))
        events = (json.loads(line) for path in paths for line in path.read_text(encoding="utf-8").splitlines())
        if row["run_id"]:
            events = (event for event in events if event.get("agent_run_id") == row["run_id"])
        elif trial.get("stage") != "RECORDED":
            # 本目录独属于一条受控聊天。工作进程超时时可能还来不及回写 run_id。
            events = (event for event in events if event.get("agent_run_id"))
        else:
            events = ()
        result["rule_effects"], result["runtime_events"], scope_losses = _event_feedback(events)
        answer = (trial.get("receipt") or {}).get("evidence_answer_result") or {}
        if row["response_type"] == "evidence_answer":
            result["visible_missing_requirement_count"] = len(answer.get("missing_requirements") or [])
        if scope_losses:
            result["evidence_scope_losses"] = scope_losses
            if safe_status := _code(answer.get("status")):
                result["delivered_evidence_status"] = safe_status
        if row["response_type"] == "file_search_results" and case.expected_kind == "EVIDENCE_ANSWER":
            result["delivery_gap"] = ("STOPPED_AT_FILE_LIST" if "evidence-answer" not in result["tools"]
                                      else "ANSWER_ATTEMPT_NOT_SELECTED")
        feedback.append(result)
    return feedback
