"""保护固定候选、完整保留题分母、真实重放和人工决策类型。"""

import json

import pytest

from app.modules.evidence_evaluation.frozen_inputs import digest, write_new_json
from app.modules.evidence_harness import holdout_comparison as holdout, repair_versions as repair
from app.modules.evidence_harness.feedback import _read
from app.modules.evidence_harness.improvement import adaptive_policy as policy
from app.modules.evidence_harness.improvement.isolation import file_manifest
from app.modules.evidence_harness.routing.dataset import freeze
from app.tests.test_adaptive_iteration import routing, c_data, fast_os, source, isolated_provider_env
from app.tests.test_adaptive_validation import validation_factory
from app.tests.test_repair_versions import prepare, checked_freeze


def frozen_holdout(routing, c_data):
    """沿用原保留题，并添加一条新的空会话澄清输入。"""
    original, ref = _read(c_data["dataset"])
    annotations = [row for row in original["annotations"] if row["split"] == "HOLDOUT"]
    sample_ids = {r["case_id"] for r in annotations}
    inputs = original["inputs"]
    cases = [row for row in inputs["cases"] if row["case_id"] in sample_ids]
    fresh = {**cases[0], "case_id": "H003", "source_run_ref": digest("new-holdout-run"),
             "question": "请继续说的那件事。"}
    annotations.append({**annotations[0], "case_id": fresh["case_id"], "family_ids": ["clarification"],
        "expected_route": "OTHER", "expected_decision_type": "CLARIFY", "reason": "空对话先问清任务。"})
    folder = routing.root / "datasets/independent-holdout"
    write_new_json(folder / "inputs.json", {**inputs, "cases": cases + [fresh]})
    gold = [{k: row[k] for k in ("case_id", "expected_route", "reason", "confirmed")} for row in annotations]
    write_new_json(folder / "gold.json", {"cases": gold})
    dataset = folder / "cases-v1.json"
    freeze(inputs_path=folder / "inputs.json", gold_path=folder / "gold.json", output=dataset)
    raw, cases_ref = _read(dataset)
    annotations_path = folder / "confirmed-annotations.json"
    write_new_json(annotations_path, {"cases": annotations, "cases_sha256": digest(annotations),
        "inputs_sha256": raw["inputs_sha256"], "routing_gold_sha256": raw["gold_sha256"]})
    write_new_json(folder / "manifest.json", {"stage": "ROUTING_GOLD_FROZEN", "evaluation_scope": "INITIAL_ROUTING",
        "case_count": 3, "existing_holdout_count": 2, "new_holdout_count": 1, "frozen_cases_sha256": cases_ref,
        "frozen_inputs_sha256": raw["inputs_sha256"], "frozen_routing_gold_sha256": raw["gold_sha256"],
        "confirmed_annotations_sha256": _read(annotations_path)[1], "legacy_frozen_source_sha256": ref})
    return dataset


def test_fixed_holdout_dry_run_replay_and_tampering(routing, c_data, source, monkeypatch):
    """两组真实转换和评分，候选只看首轮模型请求，而且假分数无法通过复算。"""
    freeze_opts = prepare(routing, source, monkeypatch, count=1)
    checked_freeze(freeze_opts)
    dataset = frozen_holdout(routing, c_data)
    probes = {k: True for k in ("compile", "read_blocked", "write_blocked", "network_blocked", "exec_blocked")}
    monkeypatch.setattr(holdout, "probe_sandbox", lambda *a, **kw: probes)
    monkeypatch.setattr(holdout, "run_checks", lambda *a: policy.expected_checks())
    requests = []
    fallback = validation_factory(requests=requests)

    class Clarification:
        def __init__(self, arm):
            self.arm = arm

        def complete_json_with_usage(self, **request):
            """同为 OTHER，只有实际 CLARIFY 得分。"""
            requests.append({"arm": self.arm, **request})
            base = {"intent": "GENERAL_CHAT", "user_goal": "询问要继续哪件事"}
            if self.arm == "candidate":
                return {**base, "decision_type": "CLARIFY", "clarification": {"question": "你指的是哪件事？"}}, {}
            return {**base, "decision_type": "DIRECT_RESPONSE", "direct_response": "可以。"}, {}

    def factory(arm, case, repetition):
        return Clarification(arm) if case.case_id == "H003" else fallback(arm, case, repetition)

    output = routing.root / "experiments/harness-v1/holdout-test"
    opts = dict(batch_dir=freeze_opts["output"], version="0001", dataset_path=dataset, output=output,
        settings=routing.settings, authorization=repair.Authorization(max_total_requests=36), source="fake")
    source_before = file_manifest(freeze_opts["output"])
    checked = holdout.check(**opts)
    assert not output.exists() and not requests and checked["planned_trials"] == 12
    report = holdout.run(**opts, backend_factory=factory)
    if report["decision"] == "INVALID_EXPERIMENT":
        holdout._compare(output)
    assert report["stage"] == "COMPLETED" and report["holdout_evaluated"]
    assert report["evaluation_scope"] == "HOLDOUT_ONLY" and report["advisor_calls"] == 0
    assert report["requests_used"] == len(requests)
    assert report["cohorts"]["NEW_HOLDOUT"]["candidate"]["correct"] == 2
    assert report["cohorts"]["NEW_HOLDOUT"]["control"]["correct"] == 0
    assert report["cohorts"]["EXISTING_HOLDOUT"]["candidate"]["planned"] == 4
    assert all("expected_route" not in req["user_payload"] and "expected_decision_type" not in req["user_payload"] for req in requests)
    assert file_manifest(freeze_opts["output"]) == source_before
    (output / "comparison.json").write_text(json.dumps({"decision": "FAKE_CACHED_WIN"}))
    assert holdout.compare(output) == report

    # 重写试次也不能通过目录完整性核验。
    path = next((output / "trials").glob("*.json"))
    path.write_text("{}")
    assert holdout.compare(output)["decision"] == "INVALID_EXPERIMENT"
    with pytest.raises(ValueError, match="HOLDOUT_BUDGET_BELOW_TRIAL_COUNT"):
        holdout.run(**{**opts, "output": output.with_name("under-budget"),
            "authorization": repair.Authorization(max_total_requests=11)}, backend_factory=factory)
