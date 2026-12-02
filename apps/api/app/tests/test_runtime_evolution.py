"""保护自主改进真实入口、验证隔离边界及多轮反馈的回归测试。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.modules.agent import evolution_policy
from app.modules.agent.evolution_delivery import select_grounded_delivery
from app.modules.agent.graph import (
    _experimental_source_recovery, _tool_call_signature, evidence_or_change, observe_tool_result, planning,
    route_after_observation, tool_dispatch,
)
from app.modules.agent.planner import DeterministicPlanner, build_workspace_evidence_followup_plan
from app.modules.agent.state import AgentRunResult, ToolInvocationRecord
from app.modules.agent.tool_registry import ToolRegistry
from app.modules.agent.tool_schemas import EvidenceAnswerInput, SearchToolInput
from app.modules.agent.user_receipt import build_user_task_receipt
from app.modules.evidence_evaluation import frozen_inputs
from app.modules.evidence_harness import chat_e2e, chat_e2e_feedback, runtime_evolution
from app.modules.evidence_harness.chat_e2e_scoring import Dataset
from app.tests.test_chat_e2e import DOC, VERSION, _case, _record


@pytest.mark.parametrize("source", ["__import__('os')", "grounded.__class__", "R034", "'answer'", "2 * 5"])
def test_candidate_code_cannot_call_or_read_arbitrary_values(source):
    """候选只能接触允许的状态和计数，禁止调用或使用题目字面量。"""
    with pytest.raises(ValueError):
        evolution_policy.normalize_rules({**evolution_policy.DEFAULT_RULES, "stop": source})


def test_candidate_changes_real_graph_observation_without_overriding_boundaries(monkeypatch):
    """保持原始引用，按候选条件补充观察或提前结束，确认与预算必须优先。"""
    marks = []
    monkeypatch.setattr(evolution_policy, "log_event", lambda event, **fields: marks.append((event, fields)))
    output = {"kind": "evidence_answer", "status": "PARTIAL", "ok": True,
              "references": [{"document_id": DOC, "evidence_items": [{"quote": "不向候选提供原文"}]}],
              "requirement_report": {"status": "COMPLETED", "requirements": [
                  {"status": "UNSUPPORTED", "missing_label": "费用"},
              ]}}
    invocation = {"tool_name": "evidence-answer", "input_json": {"document_ids": [DOC]}, "output_json": output}
    state = {"last_dispatch_tool_name": "evidence-answer", "last_dispatch_results": [output],
             "tool_invocations": [invocation, invocation], "adaptive_planner_mode": "enabled",
             "planning_round": 2, "tool_call_count": 2}
    registry = {"evidence-answer": SimpleNamespace(observation_policy="PLANNER_AFTER_EXECUTION", side_effects=False)}
    runtime = SimpleNamespace(context=SimpleNamespace(registry=registry))
    baseline = observe_tool_result(state, runtime)
    assert baseline["replan_requested"] and "evidence_verification" not in baseline["observation"]
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES,
                                              "verify": "partial", "memory": "attempts > 1"}):
        result = observe_tool_result(state, runtime)
        verify = result["observation"]["evidence_verification"]
        assert verify["confirmed_missing"] == 1 and verify["cited_documents"] == 1
        assert "quote" not in verify and DOC not in str(verify)
        assert result["observation"]["evidence_attempts"]["repeat_observation"]
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "stop": "grounded and confirmed_missing > 0",
                                              "verify": "True", "memory": "True"}):
        assert not observe_tool_result(state, runtime)["replan_requested"]
        assert not observe_tool_result({**state, "waiting_for_confirmation": True}, runtime)["replan_requested"]
        assert not observe_tool_result({**state, "tool_call_count": 5}, runtime)["replan_requested"]
    assert len(marks) == 2
    assert observe_tool_result(state, runtime) == baseline


def test_retry_reexecutes_only_the_original_tool_input_once(monkeypatch):
    """覆盖原流程禁止再次规划的已绑定文件请求，补查仍必须经过 Registry 和总预算。"""
    monkeypatch.setattr(evolution_policy, "log_event", lambda *args, **kwargs: None)
    calls = []
    inputs = {"document_ids": [DOC], "question": "核对原文。"}
    output = {"kind": "evidence_answer", "ok": True, "status": "PARTIAL",
              "requirement_report": {"status": "EVALUATION_FAILED", "requirements": []}}

    class Registry:
        def invoke(self, tool_name, tool_input):
            calls.append((tool_name, tool_input))
            return ToolInvocationRecord(tool_name=tool_name, input_json=tool_input, output_json=output, status="PARTIAL")

    step = {"tool_name": "evidence-answer", "step_id": "first", "requires_confirmation": False, "input": inputs}
    state = {"last_dispatch_tool_name": "evidence-answer", "last_dispatch_step_id": "first",
             "last_dispatch_results": [output], "tool_invocations": [
                 {"tool_name": "evidence-answer", "input_json": inputs, "output_json": output}],
             "tool_plan": {"steps": [step]}, "current_step_index": 1,
             "planning_round": 1, "tool_call_count": 1,
             "executed_tool_signatures": [_tool_call_signature(tool_name="evidence-answer", tool_input=inputs)]}
    runtime = SimpleNamespace(context=SimpleNamespace(registry=Registry()))
    assert route_after_observation({**state, **observe_tool_result(state, runtime)}) == "async_job_wait"
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "retry": "evaluation_failed"}):
        scheduled = {**state, **observe_tool_result(state, runtime)}
        assert route_after_observation(scheduled) == "tool_dispatch"
        retried = {**scheduled, **tool_dispatch(scheduled, runtime)}
        assert retried["tool_call_count"] == 2 and retried["experiment_retry_signature"] is None
        assert route_after_observation({**retried, **observe_tool_result(retried, runtime)}) == "async_job_wait"
        assert calls == [("evidence-answer", inputs)]
        blocked = {**state, "operation_plan_id": "pending"}
        assert "experiment_retry_signature" not in observe_tool_result(blocked, runtime)


@pytest.mark.parametrize("status", ["MATCHED", "ZERO_RESULTS", "POSSIBLE_ONLY", "NEEDS_CLARIFICATION"])
def test_evolution_routes_only_allowed_search_results(status, monkeypatch):
    """转接应复用原问题与严格命中，明确来源补搜不扩大范围。"""
    monkeypatch.setattr(evolution_policy, "log_event", lambda *args, **kwargs: None)
    question = "以下仅核对文件记载的当时信息。只根据2024年换届通知，说明截止日期。请引用原文。"
    search = {"result_status": status, "index_status": "READY", "ok": True, "query": question,
              "document_ids": [DOC] if status == "MATCHED" else []}
    state = {"intent": "ANSWER_QUESTION_FROM_FILES", "last_dispatch_tool_name": "hybrid-search",
             "last_dispatch_results": [search], "message": question, "planning_round": 1,
             "tool_call_count": 1, "tool_plan": {"steps": [{}]}, "current_step_index": 1}
    runtime = SimpleNamespace(context=SimpleNamespace(registry={}, catalog_snapshot={
        "enabled_tool_names": ["hybrid-search", "evidence-answer"],
    }))
    assert not observe_tool_result(state, runtime)["replan_requested"]
    rules = {**evolution_policy.DEFAULT_RULES, "route": "strict_hits > 0 or source_requery_available"}
    with evolution_policy.activate_for_trial(rules):
        observed = observe_tool_result(state, runtime)
        if status in {"POSSIBLE_ONLY", "NEEDS_CLARIFICATION"}:
            assert not observed["replan_requested"]
            return
        assert observed["replan_requested"]
        next_plan = planning({**state, **observed}, runtime)["tool_plan"]
        step = next_plan["steps"][0]
        if status == "MATCHED":
            assert step["tool_name"] == "evidence-answer"
            assert step["input"]["question"] == question and step["input"]["document_ids"] == [DOC]
        else:
            assert step["tool_name"] == "hybrid-search" and step["input"]["query"] == "2024年换届通知"
            followup = planning({**state, "experiment_route_used": True,
                "intent": "EVIDENCE_DISCOVERY", "user_intent_plan": {"source": "experiment_evidence_route"},
                "observed_document_ids": ["old-hit", DOC], "observation": {"results": [{
                    "tool_name": "hybrid-search", "result_status": "MATCHED",
                    "index_status": "READY", "document_ids": [DOC],
                }]}}, runtime)
            assert followup["tool_plan"]["steps"][0]["input"]["document_ids"] == [DOC]
        assert not observe_tool_result({**state, "intent": "SEARCH_FILES"}, runtime)["replan_requested"]
        assert not observe_tool_result({**state, "waiting_for_confirmation": True}, runtime)["replan_requested"]
        assert not observe_tool_result({**state, "experiment_route_used": True}, runtime)["replan_requested"]


def test_evolution_delivers_one_verified_receipt_and_keeps_genuine_choices(monkeypatch):
    """交付正文、引用和缺失项必须来自同一次工具调用，真实歧义和旧版本不能复用。"""
    monkeypatch.setattr(evolution_policy, "log_event", lambda *args, **kwargs: None)
    reference = {"document_id": DOC, "working_copy_id": "copy", "document_version_id": VERSION,
                 "filename": "测试通知.pdf", "availability": "AVAILABLE", "evidence_items": [
                     {"quote": "原文证据", "page_number": 1},
                 ]}
    prior = {"kind": "evidence_answer", "status": "PARTIAL", "ok": True, "answer_id": "prior-id",
             "answer": "已经核实的回答", "references": [reference]}
    choice = {"kind": "file_selection", "status": "WAITING_SELECTION", "choices": [{"document_id": DOC}]}
    inputs = {"question": "核对通知内容", "document_ids": [DOC], "answer_mode": "FOCUSED"}
    tools = [ToolInvocationRecord(tool_name="evidence-answer", input_json=inputs, output_json=result,
                                  status=result["status"]) for result in (prior, choice)]
    state = {"tool_invocations": [tool.model_dump() for tool in tools], "message": inputs["question"],
             "attachments": [{"document_id": DOC}]}
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "retain_answer": "latest_is_selection"}):
        assert select_grounded_delivery(state, lambda *_: False) is None
        assert select_grounded_delivery({**state, "attachments": []}, lambda *_: True) is None
        selected = select_grounded_delivery(state, lambda *_: True)
        assert selected["id"] == tools[0].id
        runtime = SimpleNamespace(context=SimpleNamespace(
            classification_service=None, evidence_delivery_validator=lambda *_: True,
        ))
        delivery = evidence_or_change({**state, "tool_results": [prior, choice]}, runtime)
        assert delivery["result_summary"]["evidence_answer"] == prior
        assert delivery["selected_evidence_invocation_id"] == tools[0].id
    run = AgentRunResult(agent_run_id="test", conversation_id="test", user_id="test", message_id="test",
                         intent="EVIDENCE_ANSWER", status="NEEDS_REVIEW", selected_skills=[], tool_plan={},
                         tool_results=[prior, choice], tool_invocations=tools, final_response=prior["answer"])
    assert build_user_task_receipt(run).response_type == "file_selection"
    chosen = build_user_task_receipt(run.model_copy(update={"selected_evidence_invocation_id": selected["id"]}))
    assert chosen.response_type == "evidence_answer"
    assert chosen.evidence_answer_result["answer"] == prior["answer"]
    assert chosen.evidence_answer_result["files"][0]["document_version_id"] == VERSION


def test_harness_can_requery_after_incomplete_index_without_repeating_same_plan(monkeypatch):
    """模拟旧实验索引有 34 份就绪、4 份失败但结果为空的检索状态。"""
    events = []
    monkeypatch.setattr(evolution_policy, "log_event", lambda name, **fields: events.append(fields))
    source = "2024年系主任换届工作安排通知"
    question = f"只根据{source}，说明截止日期。"
    previous = {"query": source, "document_ids": [],
                "semantic_plan": {"core_topics": [{"phrase": "系主任换届通知"}]}}
    output = {"result_status": "INDEX_FAILED", "index_status": "INDEX_FAILED", "ok": True,
              "query": source, "results": [], "document_ids": [],
              "search_completeness": {"status": "PARTIAL", "ready_file_count": 34, "failed_file_count": 4}}
    state = {"intent": "ANSWER_QUESTION_FROM_FILES", "last_dispatch_tool_name": "hybrid-search",
             "last_dispatch_results": [output], "message": question, "planning_round": 1, "tool_call_count": 1,
             "tool_invocations": [{"tool_name": "hybrid-search", "input_json": previous, "output_json": output}],
             "tool_plan": {"steps": [{}]}, "current_step_index": 1}
    runtime = SimpleNamespace(context=SimpleNamespace(
        registry={"hybrid-search": SimpleNamespace(input_model=SearchToolInput)},
        catalog_snapshot={"enabled_tool_names": ["hybrid-search", "evidence-answer"]},
    ))
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "route": "True"}):
        assert not observe_tool_result(state, runtime)["replan_requested"]
    rules = {**evolution_policy.DEFAULT_RULES, "requery_incomplete": "ready_files > failed_files and index_failed"}
    with evolution_policy.activate_for_trial(rules):
        observed = observe_tool_result(state, runtime)
        assert observed["replan_requested"] and observed["experiment_route_used"]
        step = planning({**state, **observed}, runtime)["tool_plan"]["steps"][0]
        assert step["tool_name"] == "hybrid-search" and step["input"]["query"] == source
        assert not step["input"].get("semantic_plan")
        # 同题换机构、同输入重复、有索引等待、或者预算不够时保持原处理。
        original = state["tool_invocations"][0]
        for replaced in (
            {**previous, "semantic_plan": None},
            {**previous, "semantic_plan": {"scope": {"organization_level": "COLLEGE"}}},
            {**previous, "query": "2025年系主任换届通知"},
            {**previous, "document_ids": [DOC]},
        ):
            blocked = {**state, "tool_invocations": [{**original, "input_json": replaced}]}
            assert not observe_tool_result(blocked, runtime)["replan_requested"]
        waiting = {**output, "search_completeness": output["search_completeness"] | {"pending_file_count": 1}}
        blocked = {**state, "tool_invocations": [{**original, "output_json": waiting}]}
        assert not observe_tool_result(blocked, runtime)["replan_requested"]
        assert not observe_tool_result({**state, "planning_round": 2}, runtime)["replan_requested"]
    assert sum(e.get("retried_incomplete_search", False) for e in events) == 1
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "requery_source_anchors": "ready_files > 0"}):
        observed = observe_tool_result(state, runtime)
        assert observed["experiment_route"] == "SOURCE_ANCHORS"
        anchored = planning(state | observed, runtime)
        inputs = anchored["tool_plan"]["steps"][0]["input"]
        assert inputs["query"] == source and len(inputs["semantic_plan"]["core_topics"]) == 2
        assert all(item["required"] and item["phrase"] in source for item in inputs["semantic_plan"]["core_topics"])
        multi_hit = {"ok": True, "result_status": "MATCHED", "index_status": "READY", "total_returned": 2,
                     "document_ids": [DOC, "another-doc"]}
        finished = observe_tool_result(state | anchored | {"last_dispatch_results": [multi_hit]}, runtime)
        assert not finished["replan_requested"]


def test_harness_can_choose_prior_partial_answer_after_rephrased_attempt_fails(monkeypatch):
    """模拟同一附件问答第一次部分通过、后续全部无证据的交付轨迹。"""
    events = []
    monkeypatch.setattr(evolution_policy, "log_event", lambda name, **fields: events.append(fields))
    reference = {"document_id": DOC, "working_copy_id": "copy", "document_version_id": VERSION,
                 "filename": "测试通知.pdf", "availability": "AVAILABLE",
                 "evidence_items": [{"quote": "原文证据", "page_number": 1}]}
    prior = {"kind": "evidence_answer", "status": "PARTIAL", "ok": True,
             "answer_id": "prior-id", "answer": "一条已核实结论", "references": [reference]}
    latest = {"kind": "evidence_answer", "status": "NO_EVIDENCE", "ok": True, "references": []}
    inputs = {"document_ids": [DOC], "answer_mode": "FOCUSED", "question": "第一次改写的工具问题"}
    invocations = [
        {"id": "prior", "tool_name": "evidence-answer", "input_json": inputs, "output_json": prior},
        {"id": "latest", "tool_name": "evidence-answer", "input_json": inputs | {"question": "用户原问题"},
         "output_json": latest},
    ]
    state = {"tool_invocations": invocations, "message": "用户原问题", "attachments": [{"document_id": DOC}]}
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "retain_answer": "True"}):
        assert select_grounded_delivery(state, lambda *_: True) is None
    rules = {**evolution_policy.DEFAULT_RULES,
             "retain_partial_answer": "explicit_scope_locked and latest_failed and prior_cited_documents > 0"}
    with evolution_policy.activate_for_trial(rules):
        assert select_grounded_delivery(state, lambda *_: True)["id"] == "prior"
        assert select_grounded_delivery(state, lambda *_: False) is None
        assert select_grounded_delivery({**state, "attachments": []}, lambda *_: True) is None
        invocations[-1]["output_json"] = latest | {"error": {"code": "SOURCE_CHANGED"}}
        assert select_grounded_delivery(state, lambda *_: True) is None
    assert sum(e.get("retained_partial_answer", False) for e in events) == 1


def test_legacy_evolution_rules_keep_saved_identity_and_new_actions_disabled():
    """旧候选原始条件参与散列，重放时新入口默认关闭。"""
    original = {key: "False" for key in ("stop", "retry", "verify", "memory")}
    assert evolution_policy.normalize_rules(original) == original
    with evolution_policy.activate_for_trial(original):
        assert not evolution_policy.policy_enabled("route")
        assert not evolution_policy.policy_enabled("retain_answer")
    v4 = original | {"route": "strict_hits > 0", "retain_answer": "prior_complete"}
    assert evolution_policy.normalize_rules(v4) == v4
    with evolution_policy.activate_for_trial(v4):
        assert not evolution_policy.policy_enabled("requery_incomplete")
        assert not evolution_policy.policy_enabled("retain_partial_answer")
    v7 = v4 | {"requery_incomplete": "index_failed", "retain_partial_answer": "False"}
    assert evolution_policy.normalize_rules(v7) == v7
    with evolution_policy.activate_for_trial(v7):
        assert not evolution_policy.policy_enabled("preserve_read_scope")
    v8 = v7 | {"preserve_read_scope": "prior_partial"}
    assert evolution_policy.normalize_rules(v8) == v8
    with evolution_policy.activate_for_trial(v8):
        assert not evolution_policy.policy_enabled("retain_locked_partial")
    with pytest.raises(ValueError):
        evolution_policy.normalize_rules({**evolution_policy.DEFAULT_RULES, "route": "prior_complete"})


def test_candidate_can_restore_grounded_single_file_scope_in_planning(monkeypatch):
    """只有候选选择时才沿用已验证文件，不能改范围、改要确认的计划或重复派发。"""
    question = "只根据《干部培训通知》，说明参加人员与最低学时。"
    next_question = "仅根据《干部培训通知》，说明参加人员与最低学时。"
    plan = build_workspace_evidence_followup_plan(user_goal=question, question=next_question, document_ids=[DOC])
    step = plan.steps[0].model_copy(update={"input": {"question": next_question}})
    unbound = plan.model_copy(update={"steps": [step], "slots": {}})
    output = {"kind": "evidence_answer", "status": "PARTIAL", "ok": True, "answer_id": "prior",
              "answer": "上一轮核实的内容", "references": [{"document_id": DOC, "document_version_id": VERSION,
                  "working_copy_id": "copy", "availability": "AVAILABLE",
                  "evidence_items": [{"quote": "原文", "page_number": 1}]}]}
    invocation = {"tool_name": "evidence-answer", "input_json": {"question": question, "document_ids": [DOC]},
                  "output_json": output}
    state = {"agent_run_id": "run", "conversation_id": "C", "user_id": "U", "message_id": "M",
             "message": f"以下仅核对文件记载。{question}", "intent": "ANSWER_QUESTION_FROM_FILES",
             "tool_invocations": [invocation], "planning_round": 2, "tool_call_count": 2}
    context = SimpleNamespace(registry={"evidence-answer": SimpleNamespace(input_model=EvidenceAnswerInput)},
        catalog_snapshot={"enabled_tool_names": ["evidence-answer"]}, evidence_delivery_validator=lambda *_: True,
        planner=SimpleNamespace(plan=lambda **_: unbound))
    runtime = SimpleNamespace(context=context)
    signals = []
    monkeypatch.setattr(evolution_policy, "log_event", lambda name, **fields: signals.append(fields))
    assert "document_ids" not in planning(state, runtime)["tool_plan"]["steps"][0]["input"]
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "preserve_read_scope": "prior_partial"}):
        assert planning(state, runtime)["tool_plan"]["steps"][0]["input"] == {"question": next_question, "document_ids": [DOC]}
        canonical = EvidenceAnswerInput(question=next_question, document_ids=[DOC]).model_dump()
        signature = _tool_call_signature(tool_name="evidence-answer", tool_input=canonical)
        for replacement in ({"operation_plan_id": "op"}, {"executed_tool_signatures": [signature]},
                            {"message": "仅根据《其他通知》，说明参加人员与最低学时。"}, {"tool_call_count": 5}):
            assert "document_ids" not in planning(state | replacement, runtime)["tool_plan"]["steps"][0]["input"]
        context.evidence_delivery_validator = lambda *_: False
        assert "document_ids" not in planning(state, runtime)["tool_plan"]["steps"][0]["input"]
    assert signals == [{"status": "COMPLETED", "preserved_read_scope": True}]
    context.evidence_delivery_validator = lambda *_: True
    other_doc = "41234567-89ab-4def-8abc-0123456789ab"
    selected = [{"document_id": doc} for doc in (DOC, other_doc)]
    two_docs = invocation | {"input_json": invocation["input_json"] | {"document_ids": [DOC, other_doc]}}
    multi_state = state | {"attachments": selected, "tool_invocations": [two_docs]}
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "preserve_selected_scope": "requested_documents == 2"}):
        assert planning(multi_state, runtime)["tool_plan"]["steps"][0]["input"] == {
            "question": state["message"], "document_ids": [DOC, other_doc],
        }
        step = planning(multi_state | {"attachments": selected[:1]}, runtime)["tool_plan"]["steps"][0]
        assert "document_ids" not in step["input"]


def test_feedback_projects_scope_loss_without_document_ids():
    """从有据正文变为无范围正文时记录次序和计数，文件 ID 留在宿主。"""
    start = {"event": "tool.invoke.started", "tool_name": "evidence-answer", "input_summary": {"document_ids": [DOC]}}
    checked = {"event": "evidence_answer.claims_validated", "accepted_claim_count": 3, "status": "COMPLETED"}
    unbound = {**start, "input_summary": {}}
    _effects, events, losses = chat_e2e_feedback._event_feedback([start, checked, unbound])
    assert losses == [{"prior_bound_files": 1, "next_bound_files": 0, "prior_accepted_claims": 3}]
    assert DOC not in str(events) + str(losses)
    assert not chat_e2e_feedback._event_feedback([start, {**checked, "accepted_claim_count": 0}, unbound])[2]


def test_locked_partial_delivery_keeps_the_existing_file_selection_card():
    """部分引用只能来自本轮已选文件，保留原选择入口，不能假装所有来源齐全。"""
    other_doc = "41234567-89ab-4def-8abc-0123456789ab"
    inputs = {"question": "按两份文件分别核对日期", "document_ids": [DOC, other_doc]}
    prior = {"ok": True, "kind": "evidence_answer", "status": "PARTIAL", "answer_id": "p", "answer": "已核实的部分",
             "references": [{"document_id": DOC, "document_version_id": VERSION, "working_copy_id": "copy",
                             "availability": "AVAILABLE", "evidence_items": [{"quote": "原文", "page_number": 1}]}]}
    fallback = {"kind": "file_selection", "choices": [{"document_id": other_doc}], "clarification_id": "selection"}
    tools = [ToolInvocationRecord(tool_name="evidence-answer", status="PARTIAL", input_json=inputs, output_json=prior),
             ToolInvocationRecord(tool_name="evidence-answer", status="COMPLETED",
                                  input_json=inputs | {"question": "读取两份的日期"}, output_json=fallback)]
    state = {"message": inputs["question"], "attachments": [{"document_id": x} for x in inputs["document_ids"]],
             "tool_invocations": [item.model_dump() for item in tools]}
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "retain_locked_partial": "True"}):
        selected = select_grounded_delivery(state, lambda *_: True)
        assert selected["id"] == tools[0].id
        assert select_grounded_delivery(state, lambda *_: False) is None
        assert select_grounded_delivery(state | {"attachments": []}, lambda *_: True) is None
    run = AgentRunResult(agent_run_id="run", conversation_id="C", user_id="U", message_id="M",
        intent="EVIDENCE_ANSWER", status="NEEDS_REVIEW", selected_skills=[], tool_plan={}, tool_invocations=tools,
        tool_results=[prior, fallback], selected_evidence_invocation_id=selected["id"], final_response=prior["answer"])
    receipt = build_user_task_receipt(run)
    assert receipt.response_type == "evidence_answer"
    assert receipt.evidence_answer_result["files"][0]["document_id"] == DOC
    assert receipt.file_selection_result["choices"][0]["document_id"] == other_doc


def test_candidate_can_prefer_verified_missing_only_without_new_contradiction():
    """选择先前整份回执，不拼接报告，不把后续已支持或未知的要点记成缺失。"""
    label = "具体申请预算"
    requirement = {"requirement_id": "r1", "text": label, "status": "UNSUPPORTED", "evidence_ids": [], "missing_label": label}
    prior = {"ok": True, "kind": "evidence_answer", "status": "PARTIAL", "answer_id": "p", "answer": "有依据的部分",
             "requirement_report": {"status": "PARTIAL", "requirements": [requirement]},
             "references": [{"document_id": DOC, "document_version_id": VERSION, "working_copy_id": "copy",
                             "availability": "AVAILABLE", "evidence_items": [{"quote": "原文", "page_number": 1}]}]}
    inputs = {"question": f"核对{label}", "document_ids": [DOC]}
    latest = prior | {"answer_id": "latest", "requirement_report": {
        "status": "PARTIAL", "requirements": [requirement | {"missing_label": None}],
    }}
    runs = [{"id": "prior", "tool_name": "evidence-answer", "input_json": inputs, "output_json": prior},
            {"id": "latest", "tool_name": "evidence-answer", "input_json": inputs, "output_json": latest}]
    state = {"tool_invocations": runs, "message": inputs["question"]}
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "prefer_confirmed_missing": "prior_confirmed_missing > 0"}):
        assert select_grounded_delivery(state, lambda *_: True)["id"] == "prior"
        assert select_grounded_delivery(state, lambda *_: False) is None
        latest["requirement_report"]["requirements"][0]["status"] = "SUPPORTED"
        assert select_grounded_delivery(state, lambda *_: True) is None


def test_candidate_can_review_sources_or_missing_items_once_with_same_scope():
    """在继续重规划前也能使用一次有预算的细查，同时保留全部用户范围。"""
    question = "只根据选中的两份通知，核对日期和缺失项。"
    documents = [DOC, "41234567-89ab-4def-8abc-0123456789ab"]
    output = {"ok": True, "status": "PARTIAL", "kind": "evidence_answer", "references": []}
    state = {"intent": "EVIDENCE_ANSWER", "message": question, "planning_round": 1, "tool_call_count": 1,
             "attachments": [{"document_id": d} for d in documents], "last_dispatch_tool_name": "evidence-answer",
             "last_dispatch_results": [output], "current_step_index": 1, "tool_plan": {"steps": [{}]},
             "tool_invocations": [{"tool_name": "evidence-answer", "output_json": output,
                                   "input_json": {"question": question, "document_ids": documents}}]}
    runtime = SimpleNamespace(context=SimpleNamespace(registry={}, catalog_snapshot={"enabled_tool_names": ["evidence-answer"]}))
    for rule, expected in (("review_source_coverage", "每份文件"), ("review_missing_points", "逐项核对")):
        with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, rule: "partial"}):
            update = observe_tool_result(state, runtime)
            assert update["experiment_route"] == rule and update["experiment_review_used"]
            assert route_after_observation(state | update) == "planning"
            step = planning(state | update, runtime)["tool_plan"]["steps"][0]
            assert step["tool_name"] == "evidence-answer" and step["input"]["document_ids"] == documents
            assert step["input"]["question"].startswith(question) and expected in step["input"]["question"]
            for blocker in ({"experiment_review_used": True}, {"planning_round": 3}, {"waiting_for_confirmation": True}):
                assert "experiment_route" not in observe_tool_result(state | blocker, runtime)


def test_candidate_can_recover_named_source_after_provider_failure():
    """故障降级能使用已有具名来源检索，任意聊天和已绑定范围继续原流程。"""
    context = SimpleNamespace(catalog_snapshot={"enabled_tool_names": ["hybrid-search", "evidence-answer"]})
    runtime = SimpleNamespace(context=context)
    exc = SimpleNamespace(diagnostic=SimpleNamespace(category="PROVIDER_ERROR"))
    state = {"message": "只根据《教工党支部换届通知》，说明截止日期。"}
    with evolution_policy.activate_for_trial({**evolution_policy.DEFAULT_RULES, "recover_source_search": "provider_error"}):
        update = _experimental_source_recovery(state, runtime, 1, exc)
        step = update["tool_plan"]["steps"][0]
        assert step["tool_name"] == "hybrid-search" and step["input"]["query"] == "教工党支部换届通知"
        assert _experimental_source_recovery(state | {"attachments": [{"document_id": DOC}]}, runtime, 1, exc) is None
        assert _experimental_source_recovery({"message": "帮我看看"}, runtime, 1, exc) is None


def test_failure_replay_distinguishes_correct_raw_hit_from_accepted_evidence(monkeypatch):
    """两组用相同的模拟接口错误，正确文件只出现在初步命中时不能算证据。"""
    from app.modules.evidence_harness import failure_replay

    class NoToolPlanner:
        def plan(self, **kwargs):
            return DeterministicPlanner().plan(**(kwargs | {"message": "你好"}))

    runtime = SimpleNamespace(context=SimpleNamespace(
        planner=NoToolPlanner(), registry=ToolRegistry(), adaptive_planner_mode="enabled",
        catalog_snapshot={"enabled_tool_names": ["hybrid-search", "evidence-answer"], "enabled_skill_ids": []},
    ))
    state = {"message": "只根据《教工党支部换届通知》，说明截止日期。", "user_id": DOC,
             "conversation_id": DOC, "message_id": DOC, "attachments": [], "planner_mode": "llm",
             "adaptive_planner_mode": "enabled"}

    def dispatch(state, runtime):
        query = state["tool_plan"]["steps"][0]["input"]["query"]
        failure_replay.TwoStageFileSearchService.search(
            None, exact_phrase=query, require_body_evidence=False, include_internal_match_flags=True,
        )
        return {"tool_invocations": [{"status": "COMPLETED"}]}

    def observe(state, runtime):
        return {"replan_requested": False, "observation": {"results": [
            {"document_ids": [], "result_status": "ZERO_RESULTS", "index_status": "READY"}]}}

    monkeypatch.setattr(failure_replay.graph, "tool_dispatch", dispatch)
    monkeypatch.setattr(failure_replay.graph, "observe_tool_result", observe)
    monkeypatch.setattr(failure_replay.TwoStageFileSearchService, "search", lambda _service, **_kwargs: {
        "results": [{"document_id": DOC, "filename": "关于党支部换届的通知.pdf", "_body_phrase_hit": False}],
    })
    quiet = failure_replay.offline_silent_var.set(True)
    try:
        control = failure_replay._run_arm(runtime, state, None, {DOC})
        candidate = failure_replay._run_arm(runtime, state, {
            **evolution_policy.DEFAULT_RULES, "recover_source_search": "provider_error",
        }, {DOC})
    finally:
        failure_replay.offline_silent_var.reset(quiet)
    assert control["injected_legacy_errors"] == 1 and control["outcome"] == "SEARCH_NOT_SELECTED"
    assert candidate["plan"]["source"] == "experiment_anchored_source"
    assert candidate["injected_legacy_errors"] == 0 and candidate["next_tool"] is None
    check, = candidate["phrase_checks"]
    assert check["raw_result_count"] == check["expected_file_raw_count"] == 1
    assert check["accepted_result_count"] == candidate["strict_hit_count"] == 0
    assert check["rejection_counts"] == {"BODY_AND_METADATA_PHRASE_ABSENT": 1}


@pytest.mark.parametrize("check_executed", [True, False])
def test_failure_replay_improvement_requests_once_and_checks_unseen_case(tmp_path, monkeypatch, check_executed):
    """建议器只看到主诊断，两题都要求严格命中正确文件才通过小回放。"""
    from app.modules.evidence_harness import failure_replay_improvement as improvement

    source, output = tmp_path / "source", tmp_path / "output"
    primary = {"case_id": "R014", "repetition": 1}
    baseline = {"control": {"outcome": "SEARCH_NOT_SELECTED"}, "candidate": {"phrase_checks": [{
        "raw_result_count": 1, "accepted_result_count": 0, "expected_file_raw_count": 1,
        "rejection_counts": {"BODY_AND_METADATA_PHRASE_ABSENT": 1},
    }]}}
    report = {**primary, "replay": baseline}
    calls = []

    def complete(**kwargs):
        calls.append(kwargs["user_payload"])
        return {"action": "TOPIC_WITHOUT_DOCUMENT_KIND", "reason": "用保留的主题核对来源"}, {"output_tokens": 34}

    def run_input(loaded, _settings, *, action=None):
        reference, _question = loaded
        rows = dict(baseline)
        if action:
            assert action == "TOPIC_WITHOUT_DOCUMENT_KIND"
            if reference != primary and not check_executed:
                rows["proposed"] = {"outcome": "ACTION_NOT_AVAILABLE"}
            else:
                rows["proposed"] = {"outcome": "MATCHED", "strict_hit_count": 1, "next_tool": "evidence-answer",
                                   "strict_expected_hit_count": int(reference == primary)}
        return {**reference, "replay": rows}

    def load_input(_source, case, rep):
        # 内部空白使现有的连续汉字拆词规则无法生成两个锚点。
        return {"case_id": case, "repetition": rep}, "只根据《2025年教工党支部 换届方案通知》，说明截止日期。"

    monkeypatch.setattr(improvement, "_directory", lambda path: path)
    monkeypatch.setattr(improvement.failure_replay, "_replay_paths", lambda *args: (source, output))
    monkeypatch.setattr(improvement.failure_replay, "_load_input", load_input)
    monkeypatch.setattr(improvement.failure_replay, "_run_input", run_input)
    monkeypatch.setattr(improvement.chat_e2e, "_record", lambda _path: report)
    monkeypatch.setattr(improvement.chat_e2e, "_model_identity", lambda _settings: {})
    result = improvement.improve(source=source, replay_path=tmp_path / "old" / "replay.json", output=output,
        check_case="R004", check_repetition=3, settings=SimpleNamespace(llm_enabled=True), live=True,
        backend=SimpleNamespace(complete_json_with_usage=complete))
    assert len(calls) == result["model_calls"] == 1
    assert calls[0]["feedback"]["rejected_for_missing_complete_phrase"] == 1 and "R004" not in str(calls[0])
    assert calls[0]["response_schema"]["properties"]["action"]["enum"] == ["TOPIC_WITHOUT_DOCUMENT_KIND", "NO_CHANGE"]
    assert result["decision"] == ("REPLAY_NOT_PASSED" if check_executed else "REPLAY_NOT_EXECUTED")
    assert result["cases_not_executed"] == ([] if check_executed else ["R004"])
    assert result["case_results"] == {"R014": True, "R004": False}
    assert (output / "proposal.json").is_file() and (output / "check.json").is_file()


def test_autonomous_runtime_loop_retains_improvement_and_reads_failed_round(tmp_path, monkeypatch):
    """从已封存的真实协议结果开始，连续提案、复测、选择和离线复算都不需要人工。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat_e2e, "TEST_ROOT", tmp_path)
    monkeypatch.setattr(chat_e2e.store, "TEST_ROOT", tmp_path)
    monkeypatch.setattr(frozen_inputs, "TEST_ROOT", tmp_path)
    monkeypatch.setattr(chat_e2e, "_current_versions", lambda dataset, _: {
        str(doc): VERSION for case in dataset.cases for doc in case.expected_document_ids
    })
    settings = Settings(database_url="postgresql://localhost/file_agent_evidence_test_test", llm_enabled=True)
    dataset = Dataset(schema_version="chat-e2e-dataset-v1", split="DEVELOPMENT", confirmed=True,
                      user_id=DOC, cases=[_case()])
    dataset.cases[0].facts[1].missing_requirement_any = [["奖金"]]
    holdout_doc = "11234567-89ab-4def-8abc-0123456789ab"
    holdout = dataset.model_dump_json().replace('"DEVELOPMENT"', '"HOLDOUT"').replace(DOC, holdout_doc)
    holdout = holdout.replace(_case().question, "请用这份材料核对报名日期及奖金。")
    holdout_path = tmp_path / "datasets" / "holdout.json"
    holdout_path.parent.mkdir()
    holdout_path.write_text(holdout)
    source = tmp_path / "experiments/harness-v1/source"
    output = tmp_path / "experiments/harness-v1/evolution"
    baseline = {"kind": "SNAPSHOT", "snapshot_id": "b" * 64}
    initial = chat_e2e.Budget(repetitions=2, max_chats=4)
    limits = runtime_evolution.Limits(max_total_requests=3, max_no_gain=2, repetitions=2, max_chats=12)
    gain = {**evolution_policy.DEFAULT_RULES, "stop": "grounded"}
    regression = {**gain, "verify": "partial", "memory": "attempts > 1"}

    def propose(rules, focus_rule, reason, *, start_from="RETAINED"):
        """固定建议器输出一条可核对假设，开发题 ID 来自当前题集。"""
        return {"decision": "PROPOSE", "rules": rules, "reason": reason, "start_from": start_from,
                "focus": {"rule": focus_rule, "case_ids": [dataset.cases[0].case_id], "metric": "facts"}}

    def trial(request, _remaining):
        """以固定回执和可信应用记录模拟运行结果，比较逻辑走真实读取入口。"""
        profile = request["profile"]
        rules = profile.get("runtime_rules")
        ref = chat_e2e.digest(profile) if rules is not None else profile.get("snapshot_id")
        answer = "截至8月20日。未提供奖金。" if rules != regression else "截至8月20日。"
        record = _record(answer, ref)
        record["receipt"]["evidence_answer_result"]["files"][0]["document_id"] = request["attachments"][0]
        record["audit"]["runtime_policy_applications"] = int(rules is not None)
        if rules in (gain, regression):
            directory = Path(request["log_dir"])
            directory.mkdir(parents=True)
            run_id = record["audit"]["run_id"]
            events = [{"agent_run_id": run_id, "event": "harness.runtime_policy.applied",
                       "stopped_replan": rules == gain, "retried_same_scope": False}]
            if rules == regression:
                events.extend([
                    {"agent_run_id": run_id, "event": "evidence_answer.claims_validated", "status": "PARTIAL",
                     "rejection_reason_counts": {"CLAIM_NUMBER_UNSUPPORTED": 2}, "message": "PRIVATE_LOG_TEXT"},
                    {"agent_run_id": run_id, "event": "evidence_evaluation.shadow", "status": "EVALUATION_FAILED",
                     "error_codes": ["SUPPORT_WITHOUT_EVIDENCE"], "error_details": [{
                         "category": "EVIDENCE_VALIDATION_FAILED", "stage": "SEMANTIC_EVIDENCE_VALIDATION",
                         "exception_type": "EvaluationValidationError", "http_status": 502,
                         "response_shape": {"parse_outcome": "MODEL_JSON_OBJECT", "summary": "PRIVATE_RESPONSE"},
                         "message": "PRIVATE_LOG_TEXT",
                     }]},
                    {"agent_run_id": "different-run", "event": "evidence_evaluation.shadow",
                     "error_code": "OTHER_RUN_ERROR"},
                ])
                record["audit"]["tool_failures"] = [{"tool": "evidence-answer", "status": "FAILED",
                                                     "error_code": "DUPLICATE_TOOL_CALL"}]
            (directory / "file-agent-trial.log").write_text(
                "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8",
            )
        if rules is None:
            record["audit"]["tools"] += ["evidence-answer"]
        return record

    class Advisor:
        calls = 0

        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            """第二轮必须看到第一轮复测，而不是重复读取原始基线。"""
            self.calls += 1
            assert dataset.cases[0].question not in str(user_payload)
            assert DOC not in str(user_payload) and "answer_any" not in str(user_payload)
            if self.calls == 2:
                assert user_payload["retained_rules"] == gain
                ledger = user_payload["issue_ledger"]
                assert ledger["recent_rounds"][0]["decision"] == "EFFICIENCY_GAIN"
                assert ledger["rule_trials"]["stop"]["triggered"] == 2
                assert ledger["rule_trials"]["retry"]["triggered"] == 0
                assert ledger["observed_chats"] == 8
            changes = {"stop": "grounded", "route": False} if self.calls == 1 else {"verify": "partial", "memory": "attempts > 1"}
            return propose(changes, "stop" if self.calls == 1 else "verify", "根据已有证据决定后续动作"), {
                "input_tokens": 10, "output_tokens": 10,
            }

    chat_e2e.run(dataset=dataset, output=source, control={"kind": "LEGACY"}, candidate=baseline,
                 settings=settings, budget=initial, live=True, trial=trial)
    advisor = Advisor()
    check = runtime_evolution.run(experiment=source, output=output, settings=settings, budget=limits,
                                  holdout_path=holdout_path, backend=advisor)
    assert check["max_rounds"] == 2 and advisor.calls == 0
    result = runtime_evolution.run(experiment=source, output=output, settings=settings, budget=limits,
                                   holdout_path=holdout_path, live=True, backend=advisor, trial=trial)
    assert [row["decision"] for row in result["rounds"]] == ["EFFICIENCY_GAIN", "REGRESSION"]
    assert result["retained_round"] == 1 and result["retained_profile"]["runtime_rules"] == gain
    assert result["rounds"][0]["hypothesis_result"]["status"] == "TRIGGERED_NO_GAIN"
    assert result["rounds"][1]["hypothesis_result"]["status"] == "NOT_TRIGGERED"
    assert result["advisor_requests"] == 2 and result["reserved_chats"] == 12
    assert result["holdout"] == {"decision": "EFFICIENCY_GAIN", "recorded": 4}
    assert result["automatically_adopted"] is False
    assert runtime_evolution.compare(output) == result
    assert chat_e2e._record(output / "issue-ledger-start.json")["observed_chats"] == 4
    assert chat_e2e._record(output / "issue-ledger.json")["observed_chats"] == 12

    class ContinuingAdvisor:
        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            """新实验只读取核验过的开发轮次和实际触发，不读取旧保留题。"""
            ledger = user_payload["issue_ledger"]
            assert [row["decision"] for row in ledger["recent_rounds"]] == ["EFFICIENCY_GAIN", "REGRESSION"]
            assert "archive_refs" not in ledger
            assert ledger["rule_trials"]["stop"]["triggered"] == 2
            assert holdout_doc not in str(user_payload)
            failed = ledger["cases"][dataset.cases[0].case_id]
            assert failed["candidate_fact_gaps"] == {"missing:MISSING_NOTICE_NOT_MATCHED": 2}
            assert failed["diagnostic_codes"]["DUPLICATE_TOOL_CALL"] == 2
            assert failed["diagnostic_codes"]["CLAIM_NUMBER_UNSUPPORTED"] == 2
            diagnostic = failed["examples"]["model_error"]
            assert diagnostic["stage"] == "SEMANTIC_EVIDENCE_VALIDATION" and diagnostic["http_status"] == 502
            assert diagnostic["parse_outcome"] == "MODEL_JSON_OBJECT"
            assert "PRIVATE_" not in str(user_payload) and "OTHER_RUN_ERROR" not in str(user_payload)
            assert "未提供奖金" not in str(user_payload) and "8月20日" not in str(user_payload)
            return propose(gain, "stop", "复用先前的完整候选"), {}

    followup = runtime_evolution.run(experiment=source, output=output.with_name("followup"),
        settings=settings, budget=runtime_evolution.Limits(max_total_requests=1, max_chats=4),
        history_path=output, live=True, backend=ContinuingAdvisor(), trial=trial)
    assert followup["rounds"][0]["decision"] == "DUPLICATE"
    assert followup["reserved_chats"] == 0

    class RejectThenFinishAdvisor:
        calls = 0

        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            """未通过的候选不复测，下轮只收到校验所需的安全信息。"""
            self.calls += 1
            assert "output_schema" in user_payload
            if self.calls == 1:
                return propose({"route": "PRIVATE_TOKEN", "PRIVATE_KEY": True}, "route", "检查规则的校验"), {}
            assert "PRIVATE_" not in str(user_payload)
            assert user_payload["proposal_rejections"][-1]["validation_errors"] == expected_errors
            return {"decision": "FINISH", "reason": "结束本次实验"}, {}

    expected_errors = [
        {"field_path": ["rules", "route"], "error_type": "RUNTIME_POLICY_SIGNAL_NOT_ALLOWED"},
        {"field_path": ["rules", "<unrecognized-rule>"], "error_type": "extra_forbidden"},
    ]
    rejection_output = output.with_name("rejection")
    rejection = runtime_evolution.run(experiment=source, output=rejection_output, settings=settings,
        budget=runtime_evolution.Limits(max_total_requests=2, max_chats=8), live=True,
        backend=RejectThenFinishAdvisor(), trial=trial, history_path=output)
    assert rejection["stop_reason"] == "ADVISOR_FINISHED"
    assert rejection["rounds"] == [{"round_id": 1, "decision": "FINISH"}]
    assert chat_e2e._record(rejection_output / "round-01/proposal-rejections/01.json")["validation_errors"] == expected_errors
    assert rejection["reserved_chats"] == 0 and rejection["advisor_requests"] == 2
    assert chat_e2e._record(rejection_output / "round-01/proposal.json")["decision"] == "FINISH"
    assert runtime_evolution.compare(rejection_output) == rejection

    class CorrectingAdvisor:
        calls = 0

        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            """本轮失败后收到原因，并在同一轮自己修正，上一轮开发反馈仍可读。"""
            self.calls += 1
            assert user_payload["remaining_rounds_including_current"] == 1
            ledger = user_payload["issue_ledger"]
            assert [row["decision"] for row in ledger["recent_rounds"]] == [
                "EFFICIENCY_GAIN", "REGRESSION", "FINISH",
            ]
            assert ledger["recent_rejections"][-1]["errors"] == expected_errors
            diagnostics = user_payload.get("proposal_rejections", [])
            assert [entry["validation_errors"][0]["error_type"] for entry in diagnostics] == [
                "RUNTIME_POLICY_SIGNAL_NOT_ALLOWED", "RUNTIME_POLICY_SYNTAX_NOT_ALLOWED",
            ][:self.calls - 1]
            assert all(entry["validation_errors"][0]["field_path"] == ["rules", "requery_incomplete"]
                       for entry in diagnostics)
            expression = ["zero_results", "int(ready_files)", "ready_files > 0 and index_failed"][self.calls - 1]
            return propose({"requery_incomplete": expression}, "requery_incomplete", "根据检索状态决定是否补查"), {}

    corrected_path = output.with_name("corrected")
    corrected = runtime_evolution.run(experiment=source, output=corrected_path, settings=settings,
        budget=runtime_evolution.Limits(max_total_requests=3, max_rounds=1, max_chats=4), live=True,
        backend=CorrectingAdvisor(), trial=trial, history_path=rejection_output)
    assert corrected["advisor_requests"] == 3 and corrected["reserved_chats"] == 4
    assert len(corrected["rounds"]) == 1 and corrected["rounds"][0]["recorded"] == 4
    assert sorted(p.name for p in (corrected_path / "round-01/proposal-rejections").glob("*.json")) == ["01.json", "02.json"]
    assert {chat_e2e._record(path)["round_id"] for path in (corrected_path / "calls").glob("*.finished.json")} == {1}
    assert runtime_evolution.compare(corrected_path) == corrected

    class CompactAdvisor:
        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            """精简模式实际发送三项反馈，仍允许使用全部运行规则。"""
            assert set(user_payload["issue_ledger"]) == {"cases"}
            failed = user_payload["issue_ledger"]["cases"][dataset.cases[0].case_id]
            assert set(failed) == {"regression", "unresolved", "diagnostic"}
            assert failed["regression"]["facts"] == [4, 2]
            assert "MISSING_NOTICE_NOT_MATCHED" in failed["unresolved"]
            assert len(user_payload["rule_signals"]) == 16 and "output_schema" in user_payload
            assert user_payload["retained_rules"] == evolution_policy.DEFAULT_RULES
            return {"decision": "FINISH", "reason": "精简输入验证"}, {}

    compact_path = output.with_name("compact")
    compact = runtime_evolution.run(experiment=source, output=compact_path, settings=settings,
        budget=runtime_evolution.Limits(max_total_requests=1, max_chats=4), live=True,
        backend=CompactAdvisor(), trial=trial, history_path=output, compact_feedback=True)
    assert compact["stop_reason"] == "ADVISOR_FINISHED" and compact["advisor_requests"] == 1
    assert chat_e2e._record(compact_path / "source.json")["advisor_feedback_mode"] == "COMPACT"
    assert chat_e2e._record(compact_path / "issue-ledger-start.json")["observed_chats"] == 12

    class DuplicateThenCorrectAdvisor:
        calls = 0

        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            """退步后再提同一规则会收到旧判定，并可在同一轮自主改成新版本。"""
            self.calls += 1
            if self.calls >= 2:
                attempt, = user_payload["recent_attempts"]
                assert attempt["decision"] == "REGRESSION" and attempt["recorded"] == 4
                assert attempt["changed_rules"]["verify"] == "partial"
                assert attempt["regressions"][dataset.cases[0].case_id]["facts"] == [4, 2]
            if self.calls == 3:
                assert user_payload["proposal_rejections"] == [{"attempt": 1, "decision": "DUPLICATE",
                    "matched_trial": {"order": 1, "decision": "REGRESSION"}}]
                return propose(gain, "stop", "验证不同条件"), {}
            return propose(regression, "verify", "验证原候选"), {}

    memory_path = output.with_name("memory")
    memory_result = runtime_evolution.run(experiment=source, output=memory_path, settings=settings,
        budget=runtime_evolution.Limits(max_total_requests=3, max_rounds=2, max_chats=8), live=True,
        backend=DuplicateThenCorrectAdvisor(), trial=trial, compact_feedback=True)
    assert [row["decision"] for row in memory_result["rounds"]] == ["REGRESSION", "EFFICIENCY_GAIN"]
    assert memory_result["advisor_requests"] == 3 and memory_result["reserved_chats"] == 8
    assert chat_e2e._record(memory_path / "calls/0003.finished.json")["round_id"] == 2
    assert chat_e2e._record(memory_path / "round-02/proposal-rejections/01.json")["decision"] == "DUPLICATE"
    assert chat_e2e._record(memory_path / "issue-ledger.json")["recent_rejections"][-1]["matched_trial"]["decision"] == "REGRESSION"
    assert runtime_evolution.compare(memory_path) == memory_result

    class InterruptedAdvisor:
        calls = 0

        def complete_json_with_usage(self, **kwargs):
            """修正请求失效时，已经封存的重复拒绝可由下一次实验恢复。"""
            self.calls += 1
            if self.calls > 1:
                raise RuntimeError("固定故障")
            return propose(gain, "stop", "重复候选"), {}

    interrupted_path = output.with_name("interrupted-advisor")
    interrupted = runtime_evolution.run(experiment=source, output=interrupted_path, settings=settings,
        budget=runtime_evolution.Limits(max_total_requests=2, max_rounds=1, max_chats=4), live=True,
        backend=InterruptedAdvisor(), trial=trial, history_path=output)
    assert interrupted["stage"] == "FAILED" and interrupted["reserved_chats"] == 0
    history, _, _ = runtime_evolution._load_prior_rounds(interrupted_path, output=output.with_name("resume-advisor"),
        meta=chat_e2e._record(source / "experiment.json"), baseline=baseline)
    assert history[-1]["proposal_rejections"][0]["matched_trial"] == {"order": 1, "decision": "EFFICIENCY_GAIN"}

    class RevisingArchivedAdvisor:
        calls = 0

        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            """模型选择历史起点，宿主仅接受已核验的开发题和起点编号。"""
            self.calls += 1
            assert user_payload["starting_points"]["T1"]["rules"] == {"stop": "grounded"}
            if self.calls == 1:
                return propose({"retry": True}, "retry", "假设补查更完整", start_from="T999"), {}
            assert user_payload["proposal_rejections"][-1]["validation_errors"][0]["error_type"] == "UNKNOWN_STARTING_POINT"
            return propose({"retry": True}, "retry", "保留提前结束并比较补查", start_from="T1"), {}

    revision = output.with_name("revise-archived")
    revised = runtime_evolution.run(experiment=source, output=revision, settings=settings,
        budget=runtime_evolution.Limits(max_total_requests=2, max_rounds=1, max_chats=4), live=True,
        backend=RevisingArchivedAdvisor(), trial=trial, history_path=output, compact_feedback=True)
    assert revised["rounds"][0]["start_from"] == "T1" and revised["advisor_requests"] == 2
    revised_trial = chat_e2e._record(revision / "round-01/retest/experiment.json")
    assert revised_trial["profiles"]["control"] == baseline
    assert revised_trial["profiles"]["candidate"]["runtime_rules"] == gain | {"retry": "True"}
    revised_decision = chat_e2e._record(revision / "round-01/decision.json")
    assert revised_decision["changes_from_start"] == {"retry": "True"}
    assert runtime_evolution.compare(revision) == revised

    (output / "round-02/decision.json").write_text("{}")
    with pytest.raises(ValueError, match="RUNTIME_EVOLUTION_ARTIFACT_CHANGED"):
        runtime_evolution.compare(output)


def test_issue_ledger_keeps_diagnoses_without_growing_with_repeated_runs():
    """反复发生的失败累计次数，原始事件和文章内容不进建议器，请求大小基本稳定。"""
    event = {"event": "retrieval.phrase_strategy.phrase_completed", "raw_result_count": 1, "accepted_result_count": 0}
    row = {"case_id": "D1", "arm": "candidate", "issues": ["ANSWER_NOT_DELIVERED"],
           "response_type": "file_search_results", "expected_kind": "EVIDENCE_ANSWER",
           "facts_satisfied": 0, "facts_expected": 2, "grade": "INCOMPLETE", "grounded_answer_visible": False,
           "expected_documents_matched": False, "rule_effects": {"retried_explicit_source": 1, "retried_incomplete_search": 1},
           "runtime_events": [event] * 1000, "repetition": 1, "private_content": "隐藏原文"}
    batch = {"round_id": 1, "decision": "NO_GAIN", "rules": {"route": "True", "requery_incomplete": "True"},
             "feedback": [row], "source_experiment": "private/experiment"}
    compact = runtime_evolution.build_issue_ledger([row], [batch] * 100)
    payload = runtime_evolution._advisor_payload(compact, {}, 1)
    little = runtime_evolution._advisor_payload(runtime_evolution.build_issue_ledger([row], [batch] * 5), {}, 1)
    assert len(str(payload)) < len(str(little)) + 100
    assert compact["cases"]["D1"]["issues"]["SEARCH_FILTERED_TO_ZERO"] == 101
    assert compact["rule_trials"]["requery_incomplete"]["triggered"] == 100
    assert compact["rule_trials"]["route"]["triggered"] == 0
    assert compact["archive_refs"][-1]["experiment"] == "private/experiment"
    assert "runtime_events" not in str(payload) and "隐藏原文" not in str(payload) and "private/experiment" not in str(payload)


def test_compact_feedback_keeps_unrecorded_trials_and_omits_fully_passing_cases():
    """只把双方已录齐且完整通过的题省略，未完成的题仍进入建议反馈。"""
    solved = {"candidate": {"trials": 3, "full": 3}, "control": {"trials": 3, "full": 3}}
    cases = {"OK": {"latest": solved}, "INCOMPLETE": {
        "latest": {**solved, "candidate": {"trials": 1, "full": 1}}, "examples": {}, "diagnostic_codes": {},
    }}
    expected = {"INCOMPLETE": {"unresolved": {"CANDIDATE_RESULT_NOT_RECORDED": 1}, "diagnostic": None}}
    assert runtime_evolution.compact_issue_ledger({"cases": cases}) == {"cases": expected}


def test_hypothesis_scores_only_matched_chats_where_the_action_ran():
    """只有重点动作实际触发的配对才进入假设比较，实验边界仍单独反馈。"""
    focus = {"rule": "route", "case_ids": ["C1"], "metric": "facts", "route_action": "READ_MATCHES"}
    row = {"case_id": "C1", "repetition": 1, "issues": [], "grade": "PARTIAL", "facts_expected": 2,
           "facts_satisfied": 1, "rule_effects": {}, "grounded_answer_visible": True, "expected_documents_matched": True}
    control = {**row, "arm": "control"}
    candidate = {**row, "arm": "candidate", "facts_satisfied": 2, "rule_effects": {"routed_matched_documents": 1}}
    untouched = {**candidate, "repetition": 2, "facts_satisfied": 0,
                 "rule_effects": {"retried_explicit_source": 1, "retried_incomplete_search": 1}}
    feedback = [control, candidate, {**control, "repetition": 2}, untouched]
    evaluated = runtime_evolution.evaluate_hypothesis(focus, feedback, "REGRESSION")
    assert evaluated["status"] == "TRIGGERED_WITH_IMPROVEMENT"
    assert evaluated["targets"]["C1"] == {"paired": 2, "triggered": 1, "score_when_triggered": [1, 2]}
    assert runtime_evolution.evaluate_hypothesis({**focus, "route_action": "SOURCE_REQUERY"}, feedback, "NO_GAIN")[
        "status"] == "NOT_TRIGGERED"
    blocked = {**untouched, "issues": ["POLICY_BOUNDARY_VIOLATION"], "blocked_tools": ["extract-document-text"]}
    evaluated = runtime_evolution.evaluate_hypothesis(focus, [*feedback[:-1], blocked], "BLOCKED")
    assert evaluated["status"] == "BLOCKED"
    assert evaluated["blocked_cases"] == [{"case_id": "C1", "arm": "candidate", "tools": ["extract-document-text"]}]


def test_compact_feedback_records_discoveries_with_known_regressions():
    """只把真实触发且同题改善的动作列为线索，边界拦截和未触发结果不计。"""
    row = {"issues": [], "response_type": "evidence_answer", "expected_kind": "EVIDENCE_ANSWER",
           "facts_expected": 1, "rule_effects": {}, "runtime_events": []}
    rows = []
    for case in ("IMPROVED", "REGRESSED"):
        for repetition in (1, 2):
            for arm in ("control", "candidate"):
                succeeds = (arm == "candidate") == (case == "IMPROVED")
                rows.append({**row, "case_id": case, "repetition": repetition, "arm": arm,
                    "grade": "FULL" if succeeds else "INCOMPLETE", "facts_satisfied": int(succeeds),
                    "grounded_answer_visible": succeeds, "expected_documents_matched": succeeds,
                    "rule_effects": {"routed_matched_documents": 1} if arm == "candidate" else {}})
    entry = {"round_id": 1, "decision": "REGRESSION", "rules": {"route": "strict_hits > 0", "retry": "True"}, "feedback": rows}
    ledger = runtime_evolution.build_issue_ledger([], [entry, {**entry, "decision": "BLOCKED"}])
    payload = runtime_evolution._advisor_payload(ledger, {}, 1, compact_feedback=True)
    assert "IMPROVED" not in payload["issue_ledger"]["cases"]
    discovery, = payload["discovered_methods"]
    assert discovery["action"] == "routed_matched_documents" and discovery["case_id"] == "IMPROVED"
    observed, = discovery["observations"]
    assert observed["improved_metrics"]["full"] == [0, 2] and observed["triggered"] == 2
    assert observed["round_decision"] == "REGRESSION" and observed["other_regressed_cases"] == ["REGRESSED"]
    later = [{**r, "grade": "INCOMPLETE", "facts_satisfied": 0, "grounded_answer_visible": False,
              "expected_documents_matched": False} if r["case_id"] == "IMPROVED" and r["arm"] == "candidate"
             else {**r, "grade": "FULL", "facts_satisfied": 1, "grounded_answer_visible": True,
                   "expected_documents_matched": True} if r["case_id"] == "IMPROVED" else r for r in rows]
    ledger = runtime_evolution.build_issue_ledger([], [entry, {**entry, "feedback": later}])
    opposing = ledger["discovered_methods"][0]["recent_counterexample"]
    assert opposing["condition"] == observed["condition"] and opposing["regressed_metrics"]["full"] == [2, 0]
