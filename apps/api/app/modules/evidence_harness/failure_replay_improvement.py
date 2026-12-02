"""让建议器选择一项受控补搜动作，再在固定故障开发题上独立回放。"""

from typing import Literal, get_args

from pydantic import Field, ValidationError, field_validator

from app.modules.evidence_evaluation.frozen_inputs import digest, write_new_json
from app.modules.evidence_evaluation.validator import EvaluationValidationError, validate_safe_text
from app.modules.evidence_harness import chat_e2e, failure_replay
from app.modules.evidence_harness.chat_e2e_scoring import StrictInput
from app.modules.evidence_harness.executor import ExperimentStopped
from app.modules.evidence_harness.improvement.executor import Journal
from app.modules.evidence_harness.optimizer import _directory
from app.modules.llm.chat_client import build_chat_llm_client
from app.modules.llm.client import LLMResponseError


Action = Literal["TWO_SOURCE_ANCHORS", "TOPIC_WITHOUT_DOCUMENT_KIND", "NO_CHANGE"]


class Proposal(StrictInput):
    """建议器只能选一个已实现的输入改法，不能提供自由查询或对象 ID。"""

    action: Action
    reason: str = Field(min_length=1, max_length=300)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value):
        """只保存经过检查的简短理由。"""
        try:
            validate_safe_text(value)
        except EvaluationValidationError:
            raise ValueError("FAILURE_REPLAY_UNSAFE_REASON") from None
        return value


PROMPT = """你是文件智能体 Harness 的补搜建议器。依据给出的首轮规划错误和检索阶段计数，只从本轮可选操作中选择一个要回放验证的改法。
TWO_SOURCE_ANCHORS 将用户明确点名的来源主题拆成两个连续短语，两者必须在同一文件匹配。
TOPIC_WITHOUT_DOCUMENT_KIND 去掉来源主题末尾的泛化文种，保留一个连续主题短语。
每个动作依然要求真实命中，唯一严格命中才会进入正文计划。宿主保留原查询、年份、文号、文件权限和正文核验。
可以选择 NO_CHANGE。不得提出任意查询、文件 ID、路径、补丁或修改评分门槛。只输出 response_schema 中的对象。"""


def _eligible_actions(question):
    """宿主先确认主样本能生成检索计划，验证样本不参与可选动作筛选。"""
    source = failure_replay.graph._explicit_route_source(question)
    if not source:
        return []
    return [action for action in get_args(Action)
            if action != "NO_CHANGE" and failure_replay._candidate_semantic_plan(source, action) is not None]


def _feedback(report):
    """只投影可用于建议的数值，不发送问题、日志、正文或金标。"""
    checks = report["replay"]["candidate"]["phrase_checks"]
    fields = ("raw_result_count", "accepted_result_count", "expected_file_raw_count")
    numbers = {key: sum(check[key] for check in checks) for key in fields}
    rejected = sum(check["rejection_counts"].get("BODY_AND_METADATA_PHRASE_ABSENT", 0) for check in checks)
    if len(checks) != 1 or not numbers["expected_file_raw_count"] or numbers["accepted_result_count"] or not rejected:
        raise ValueError("FAILURE_REPLAY_EXPECTED_FILTER_LOSS_REQUIRED")
    return {"fault": "PROVIDER_ERROR", "previous_action": "EXACT_SOURCE",
            "diagnosis": "BODY_AND_METADATA_PHRASE_ABSENT", "rejected_for_missing_complete_phrase": rejected, **numbers}


def _passed(summary):
    """只有改法将正确文件唯一转入正文，且旧候选未做到，才算改善。"""
    rows = summary["replay"]
    old, new = rows["candidate"], rows["proposed"]
    return (old.get("next_tool") != "evidence-answer" and new.get("outcome") == "MATCHED"
            and new.get("strict_hit_count") == new.get("strict_expected_hit_count") == 1
            and new.get("next_tool") == "evidence-answer")


def improve(*, source, replay_path, output, check_case, check_repetition, settings, live=False, backend=None):
    """预检只读取封存输入，真实模式最多调用一次建议器并回放两个开发题。"""
    source, output = failure_replay._replay_paths(source, output, settings)
    parent = _directory(replay_path.parent)
    if replay_path.name != "replay.json" or (parent / "replay.json").is_symlink() or parent.is_relative_to(output):
        raise ValueError("FAILURE_REPLAY_REPORT_PATH_INVALID")
    report = chat_e2e._record(parent / "replay.json")
    primary_key = (report["case_id"], report["repetition"])
    primary = failure_replay._load_input(source, *primary_key)
    if any(report.get(key) != value for key, value in primary[0].items()):
        raise ValueError("FAILURE_REPLAY_REPORT_SOURCE_CHANGED")
    if check_case == primary_key[0]:
        raise ValueError("FAILURE_REPLAY_DISTINCT_CHECK_CASE_REQUIRED")
    additional = failure_replay._load_input(source, check_case, check_repetition)
    eligible = _eligible_actions(primary[1])
    planned = {"primary": primary_key[0], "check_case": check_case, "max_advisor_requests": int(bool(eligible)),
               "eligible_actions": eligible,
               "model_calls": 0, "answer_quality": "NOT_EXECUTED", "automatically_adopted": False}
    feedback = _feedback(report)
    if not live:
        return {**planned, "stage": "CHECK_PASSED", "feedback": feedback}

    if not eligible:
        result = {**planned, "stage": "COMPLETED", "decision": "NO_ELIGIBLE_ACTION"}
        write_new_json(output / "summary.json", result)
        return result
    if not settings.llm_enabled:
        raise ValueError("CHAT_E2E_INDEPENDENT_LLM_RUNTIME_REQUIRED")
    if failure_replay._run_input(primary, settings) != report:
        raise ValueError("FAILURE_REPLAY_BASELINE_CHANGED")
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    write_new_json(output / "feedback.json", {"report_ref": digest(report), "feedback": feedback, "eligible_actions": eligible})
    journal = Journal(output, chat_e2e.Budget(max_active_seconds=180), profile_ref=digest(chat_e2e._model_identity(settings)))
    result = {**planned, "stage": "COMPLETED", "decision": "NOT_RUN"}
    try:
        schema = Proposal.model_json_schema()
        allowed = [*eligible, "NO_CHANGE"]
        schema["properties"]["action"]["enum"] = allowed
        raw = journal.call(backend or build_chat_llm_client(settings), role="ADVISOR", round_id=1,
                           system_prompt=PROMPT, user_payload={"feedback": feedback, "available_actions": allowed, "response_schema": schema})
        proposal = Proposal.model_validate(raw)
        if proposal.action not in allowed:
            raise ValueError("FAILURE_REPLAY_ACTION_NOT_ELIGIBLE")
        write_new_json(output / "proposal.json", proposal.model_dump())
        result.update(action=proposal.action, decision="NO_CHANGE")
        if proposal.action != "NO_CHANGE":
            tested, outcomes = {}, {}
            not_executed = []
            for label, loaded in (("primary", primary), ("check", additional)):
                journal.remaining()
                trial = failure_replay._run_input(loaded, settings, action=proposal.action)
                if label == "primary" and (trial["replay"]["candidate"] != report["replay"]["candidate"]
                                           or trial["replay"]["control"] != report["replay"]["control"]):
                    raise ValueError("FAILURE_REPLAY_BASELINE_CHANGED")
                write_new_json(output / f"{label}.json", trial)
                case_id = trial["case_id"]
                applied = trial["replay"]["proposed"]
                outcomes[case_id] = applied["outcome"]
                tested[case_id] = _passed(trial)
                if applied["outcome"] in {"ACTION_NOT_AVAILABLE", "RECOVERY_NOT_SELECTED", "SEARCH_NOT_SELECTED"}:
                    not_executed.append(case_id)
            if not_executed:
                decision = "REPLAY_NOT_EXECUTED"
            else:
                decision = "REPLAY_PASSED" if all(tested.values()) else "REPLAY_NOT_PASSED"
            result.update(decision=decision, case_results=tested, case_outcomes=outcomes, cases_not_executed=not_executed)
    except LLMResponseError:
        result.update(stage="FAILED", stop_reason="FAILURE_REPLAY_ADVISOR_FAILED")
    except ValidationError:
        result.update(stage="STOPPED", stop_reason="FAILURE_REPLAY_PROPOSAL_INVALID")
    except (ValueError, ExperimentStopped) as exc:
        result.update(stage="STOPPED", stop_reason=exc.args[0])
    except KeyboardInterrupt:
        result.update(stage="INTERRUPTED", stop_reason="USER_INTERRUPTED")
    result["model_calls"] = journal.used
    write_new_json(output / "summary.json", result)
    return result
