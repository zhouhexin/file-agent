"""保护真实聊天评分入口、保留题隔离和逐次回执复算。"""

import json
from pathlib import Path
import uuid

import pytest

from app.core.config import Settings
from app.modules.evidence_harness import chat_e2e
from app.modules.evidence_harness.chat_e2e_scoring import Case, Dataset, grade


DOC = "01234567-89ab-4def-8abc-0123456789ab"
VERSION = "21234567-89ab-4def-8abc-0123456789ab"


def _case():
    return Case(case_id="D1", question="只根据通知回答截止日期，并说明通知有没有写奖金。",
                expected_kind="EVIDENCE_ANSWER", attachments=[DOC], expected_document_ids=[DOC], facts=[
                    {"fact_id": "date", "answer_any": [["8月20日"]], "quote_any": [["8月20日"]],
                     "citation_document_ids": [DOC]},
                    {"fact_id": "missing", "answer_any": [["未提供", "奖金"], ["没有写", "奖金"]]},
                ])


def _record(answer, profile, response_type="evidence_answer", *, version=VERSION):
    return {"stage": "RECORDED", "duration_ms": 4000, "audit": {"run_id": str(uuid.uuid4()),
        "profile_ref": profile, "tools": ["evidence-answer"], "blocked_tools": [], "has_operation_plan": False},
        "receipt": {"response_type": response_type, "task_status": "completed", "evidence_answer_result": {
            "answer": answer, "files": [{"document_id": DOC, "document_version_id": version,
                "evidence_items": [{"page_number": 1, "quote": "报名截至 8 月 20 日。"}]}]}}}


def test_scoring_uses_visible_answer_facts_and_current_citations():
    # 路由和引用都有，只答出一项仍只是部分通过。
    case = _case()
    versions = {DOC: VERSION}
    answer = "截至 8 月 20 日。原文未提供奖金。"
    assert grade(case, _record("截至8月20日。", None), versions)["grade"] == "PARTIAL"
    assert grade(case, _record(answer, None), versions)["grade"] == "FULL"
    assert grade(case, _record(answer, None, "file_selection"), versions)["issues"] == ["ANSWER_NOT_DELIVERED"]
    assert grade(case, _record(answer, None, version="old"), versions)["issues"] == ["STALE_CITATION"]

    # 界面截短引用时，可按同一已显示定位核对原引用，不能借未展示的另一页补分。
    clipped = _record(answer, None)
    clipped["receipt"]["evidence_answer_result"]["files"][0]["evidence_items"][0]["quote"] = "通知摘要……"
    diagnostics = {}
    clipped_grade = grade(case, clipped, versions, diagnostics=diagnostics)
    assert clipped_grade == grade(case, clipped, versions)
    assert clipped_grade["grade"] == "PARTIAL"
    assert diagnostics["fact_failures"] == [{"fact_id": "date", "reason": "LOCATABLE_QUOTE_NOT_MATCHED"}]
    assert diagnostics["source_coverage"]["cited_expected"] == 1
    reference = {"document_id": DOC, "document_version_id": VERSION, "quote": "报名截至 8 月 20 日。"}
    clipped["audit"]["citation_sources"] = [{**reference, "page_number": 2}]
    assert grade(case, clipped, versions)["grade"] == "PARTIAL"
    clipped["audit"]["citation_sources"][0]["page_number"] = 1
    assert grade(case, clipped, versions)["grade"] == "FULL"


def test_scoring_credits_missing_list_only_for_explicitly_annotated_omission():
    """缺失提示可满足人工标注的缺失项，仍需用正文及引用核对真实事实。"""
    case = _case()
    trial = _record("截至8月20日。", None)
    evidence = trial["receipt"]["evidence_answer_result"]
    evidence["missing_requirements"] = ["报名日期", "奖金"]
    assert grade(case, trial)["facts_satisfied"] == 1
    case.facts[1].missing_requirement_any = [["奖金"]]
    assert grade(case, trial)["grade"] == "FULL"
    evidence["answer"] = ""
    assert grade(case, trial)["facts_satisfied"] == 1
    trial["receipt"]["response_type"] = "file_selection"
    assert grade(case, trial)["facts_satisfied"] == 0


def test_live_trials_are_graded_and_advisor_uses_only_development(tmp_path, monkeypatch):
    # 两轮候选由实际回执打分，建议器只拿分数与固定诊断，不拿题干、附件和人工预期。
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat_e2e, "TEST_ROOT", tmp_path)
    monkeypatch.setattr(chat_e2e.store, "TEST_ROOT", tmp_path)
    monkeypatch.setattr(chat_e2e, "_current_versions", lambda *_: {DOC: VERSION})
    settings = Settings(database_url="postgresql://localhost/file_agent_evidence_test_test", llm_enabled=True)
    dataset = Dataset(schema_version="chat-e2e-dataset-v1", split="DEVELOPMENT", confirmed=True,
                      user_id=DOC, cases=[_case()])
    budget = chat_e2e.Budget(repetitions=2, max_chats=4)
    root = tmp_path / "experiments/harness-v1"
    control = {"kind": "LEGACY"}
    old = {"kind": "EXPERIMENT", "instruction": "保留任务范围。"}

    def trial(request, _remaining):
        arm = request["profile"]
        identity = chat_e2e.digest(arm) if arm["kind"] == "EXPERIMENT" else None
        text = "截至8月20日。" if arm in (control, old) else "截至8月20日。原文未提供奖金。"
        result = _record(text, identity)
        directory = Path(request["log_dir"])
        directory.mkdir(parents=True)
        event = {"agent_run_id": result["audit"]["run_id"], "event": "tool.invoke.started",
                 "tool_name": "evidence-answer", "input_summary": {"document_ids": [DOC]}, "message": "PRIVATE_DATA"}
        (directory / "file-agent-trial.log").write_text(json.dumps(event) + "\n")
        return result

    assert chat_e2e.run(dataset=dataset, output=root / "start", control=control, candidate=old,
                        settings=settings, budget=budget)["model_calls"] == 0
    baseline = chat_e2e.run(dataset=dataset, output=root / "start", control=control, candidate=old,
                            settings=settings, budget=budget, live=True, trial=trial)
    assert baseline["decision"] == "NO_GAIN" and baseline["recorded"] == 4

    class Advisor:
        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            assert str(dataset.cases[0].question) not in str(user_payload)
            assert DOC not in str(user_payload) and "facts" not in user_payload
            assert user_payload["feedback"]["candidate"]["issues"]["REQUIRED_FACTS_MISSING"] == 2
            return {"decision": "PROPOSE_POLICY", "instruction": "保留范围并核对所有问题。"}, {}

    improved = chat_e2e.improve(experiment=root / "start", output=root / "improve", settings=settings,
                                budget=budget, live=True, backend=Advisor(), trial=trial)
    assert improved["decision"] == "IMPROVED" and improved["advisor_requests"] == 1
    report = chat_e2e.compare(root / "improve/retest")
    assert report["arms"]["candidate"]["grades"] == {"FULL": 2}

    class FocusedAdvisor:
        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            assert DOC not in str(user_payload) and str(dataset.cases[0].question) not in str(user_payload)
            focused = user_payload["focused_experiment"]
            assert "question" in focused["evidence_answer_input_schema"]["properties"]
            assert focused["coverage"]["control"]["complete_sources_but_omissions"] == 2
            assert focused["recorded_evidence_stages"]["candidate"]["answer_tool_attempts_with_exact_expected_scope"] == 2
            assert "PRIVATE_DATA" not in str(user_payload)
            assert user_payload["history"]["decision"] == "IMPROVED"
            return {"decision": "PROPOSE_POLICY", "instruction": "调用证据回答时保留全部问题要求。"}, {}

    def focused_trial(request, remaining):
        if request["profile"] != old:
            assert request["profile"]["instruction"] == old["instruction"] + "\n\n调用证据回答时保留全部问题要求。"
        return trial(request, remaining)

    focused = chat_e2e.improve(experiment=root / "start", output=root / "focused", settings=settings,
                               budget=budget, live=True, backend=FocusedAdvisor(), trial=focused_trial,
                               focus="answer-omission", feedback_experiment=root / "improve/retest")
    assert focused["decision"] == "IMPROVED" and focused["advisor_requests"] == 1

    holdout = dataset.model_copy(update={"split": "HOLDOUT"})
    chat_e2e.run(dataset=holdout, output=root / "holdout", control=control, candidate=old,
                 settings=settings, budget=budget, live=True, trial=trial)
    with pytest.raises(ValueError, match="CHAT_E2E_COMPLETE_DEVELOPMENT_REQUIRED"):
        chat_e2e.improve(experiment=root / "holdout", output=root / "leak", settings=settings, budget=budget)
