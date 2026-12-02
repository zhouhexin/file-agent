"""复测反馈连接验收：只替可信重放接口，不使用真实模型或伪造对外成绩。"""

from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

from app.modules.evidence_evaluation.frozen_inputs import digest
from app.modules.evidence_harness import repair_feedback as feedback, repair_versions as repair


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    """提供私有文件，比较器和批次重建用明确替身隔离，参数模型仍用真实实现。"""
    monkeypatch.setattr(feedback.store, "TEST_ROOT", tmp_path)
    monkeypatch.setattr(feedback, "_directory", lambda p: p)
    source = tmp_path / "test"
    (source / "versions/0001/trials").mkdir(parents=True)
    (source / "calls").mkdir()
    (source / "integrity.json").write_text('{}')
    (source / "experiment.json").write_text(json.dumps({"batch": "batch", "profile": {"provider": "fake"},
        "development_inputs_ref": "a" * 64, "development_gold_ref": "b" * 64, "baseline_manifest": {}}))
    result = {"plan": {"tool_plan": {"steps": [{"tool_name": "hybrid-search", "input": {
        "query": "测试来源", "semantic_plan": {"core_topics": [{"phrase": "甲" * 35}]}}}]}}}
    for arm in ["control", "candidate"]:
        (source / f"versions/0001/trials/{arm}.json").write_text(json.dumps({"arm": arm, "case_id": "R001", "repetition": 1, "result": result}))
    report = {"stage": "COMPLETED", "phase": "TEST", "evaluation_scope": "DEVELOPMENT_ONLY", "holdout_evaluated": False,
              "versions": [{"version": "0001", "status": "COMPLETED", "policy_ref": "c" * 64, "score": {
                  "decision": "REGRESSION", "rows": [], "arms": {a: {"correct": n, "planned": 46} for a, n in [("control", 20), ("candidate", 40)]}}}]}
    monkeypatch.setattr(repair, "_compare", lambda directory: report)
    monkeypatch.setattr(repair, "load_batch", lambda path: {"checked": {"cases": [SimpleNamespace(case_id="R001")]},
        "versions": [{"version": "0001", "candidate": {"instruction": "当前已测候选"}}]})
    monkeypatch.setattr(feedback, "feedback_packet", lambda *args: {"items": [{"feedback_id": "d" * 64}], "split": "DEVELOPMENT"})
    data = {"schema_version": "recorded-contract-diagnostics-v2", "repair_test_source": "test", "version": "0001",
            "source_integrity_sha256": hashlib.sha256(b'{}').hexdigest()}
    return data, report


def test_latest_feedback_records_actual_length_and_measured_history(recorded):
    """35/30事实来自真实输入模型，40/46来自可信比较接口，未返回任何人工答案。"""
    data, _ = recorded
    value = feedback.latest_context(data)
    assert value["history_entry"]["arms"]["candidate"] == {"correct": 40, "planned": 46}
    assert value["candidate_instruction"] == "当前已测候选"
    assert len(value["parameter_observations"]) == 2
    assert all(x["actual_length"] == 35 and x["limits"]["max_length"] == 30 for x in value["parameter_observations"])


@pytest.mark.parametrize("kind", ["changed", "incomplete", "holdout", "wrong_version", "cycle"])
def test_unverified_feedback_never_reaches_advisor(recorded, monkeypatch, kind):
    """篡改、未完成、保留结果和递归来源在请求前一律拒绝。"""
    data, report = recorded
    if kind == "changed": data["source_integrity_sha256"] = "0" * 64
    elif kind == "incomplete": report["stage"] = "STOPPED"
    elif kind == "holdout": report["holdout_evaluated"] = True
    elif kind == "wrong_version": data["version"] = "9999"
    else: monkeypatch.setattr(repair, "_compare", lambda directory: feedback.latest_context(data))
    with pytest.raises(ValueError, match="REPAIR_FEEDBACK_"):
        feedback.latest_context(data)
    assert feedback._STACK.get() == ()


def test_advisor_uses_latest_feedback_and_rejects_identity_changes(monkeypatch):
    """请求使用本轮真实反馈，老反馈不冒充最新；输入、Gold身份与Profile须一致。"""
    packet = lambda char: {"schema_version": "adaptive-iteration-feedback-v1", "items": [{"feedback_id": char * 64, "source_marker": char}]}
    checked = {"inputs": {"cases": []}, "gold": [], "profile": {"provider": "fake"}, "metadata": {"baseline_manifest": {}},
               "context": {}, "reference_candidate": {"instruction": "旧参考"}, "feedback": packet('a'), "history": []}
    latest = {"development_inputs_ref": digest(checked["inputs"]), "development_gold_ref": digest(checked["gold"]),
              "profile": checked["profile"], "baseline_manifest": {}, "feedback": packet('b'),
              "history_entry": {"origin": "VERIFIED_REPAIR_TEST_DEVELOPMENT", "arms": {a: {"correct": n, "planned": 46} for a, n in [("control",20),("candidate",40)]}},
              "candidate_instruction": "当前候选", "parameter_observations": [{"actual_length": 35, "limits": {"max_length": 30}}]}
    diagnosis = {"latest_development_context": latest, "model_failures": {}}
    out = repair._payload(checked, diagnosis, 1)
    assert out["feedback"]["items"][0]["feedback_id"] == "R1F001"
    assert out["feedback"]["items"][0]["source_marker"] == "b"
    assert out["source_context"]["latest_parameter_observations"][0]["actual_length"] == 35
    assert out["source_context"]["latest_tested_candidate_instruction"] == "当前候选"
    assert "latest_development_context" not in out["source_context"]["diagnosis"]
    for key in ["development_inputs_ref", "development_gold_ref", "profile", "baseline_manifest"]:
        bad = deepcopy(diagnosis)
        bad["latest_development_context"][key] = "different"
        with pytest.raises(ValueError, match="IDENTITY_MISMATCH"):
            repair._payload(checked, bad, 1)


def test_legacy_diagnostics_do_not_get_new_fields():
    """旧诊断协议按原结构重建，不能改变旧模型请求身份。"""
    value = repair.diagnose({"calls": [], "trials": []})
    assert set(value) == {"model_failures", "parameter_errors", "intent_mapping", "fallback_observations", "certainty", "network_root_cause"}


from app.tests.test_repair_versions import routing, source, c_data, fast_os, isolated_provider_env


def test_completed_measurement_really_reaches_next_advisor_and_replays(routing, source, monkeypatch):
    """真实Fake流程从已完成复测到下一次建议、冻结、只读重建，Gold不进入请求。"""
    from app.tests.test_repair_versions import prepare, checked_freeze, planning, advice
    opts = prepare(routing, source, monkeypatch, count=1)
    checked_freeze(opts)
    output = routing.root / "experiments/harness-v1/measured"
    measured = repair.test(batch_dir=opts["output"], versions=None, output=output,
        settings=routing.settings, source="fake", authorization=repair.Authorization(max_total_requests=100),
        backend_factory=planning([]))
    assert measured["decision"] == "ALL_SELECTED_VERSIONS_TESTED", measured
    data = {"schema_version": "recorded-contract-diagnostics-v2", "repair_test_source": output.relative_to(routing.root).as_posix(),
            "version": "0001", "source_integrity_sha256": hashlib.sha256((output / "integrity.json").read_bytes()).hexdigest()}
    diagnostic = routing.root.parent / "latest.json"
    diagnostic.write_text(json.dumps(data))
    new_opts = {**opts, "diagnostics": diagnostic, "output": routing.root / "experiments/harness-v1/next"}
    requests = []
    def backend(number):
        """只替外部建议接口，记录真实宿主构造的请求再返回受限提案。"""
        client = advice(number)
        class Client:
            """不替换反馈、补丁校验或独立重放。"""
            def complete_json_with_usage(self, **request):
                """最新候选和对照结果必须在模型真正收到的请求中。"""
                requests.append(deepcopy(request))
                return client.complete_json_with_usage(**request)
        return Client()
    result = repair.freeze(**new_opts, backend_factory=backend)
    if result["decision"] == "INVALID_EXPERIMENT": repair._compare(new_opts["output"])
    assert result["decision"] == "VERSIONS_FROZEN" and result["requests_used"] == 1, result
    payload = requests[0]["user_payload"]
    assert payload["source_context"]["latest_tested_candidate_instruction"]
    assert "expected_route" not in json.dumps(payload) and "expected_decision_type" not in json.dumps(payload)
    assert repair.compare(new_opts["output"]) == result
