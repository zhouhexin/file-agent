import json

import pytest

from app.modules.evidence_harness import multi_round_policy as policy
from app.modules.evidence_harness import multi_round_tuning as tuning


def _attempt(outcome, *, more=False, answer=False, resolved=True):
    return {"outcome": outcome, "may_continue": more, "has_validated_answer": answer,
            "scope_resolved": resolved}


def _inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(tuning.store, "TEST_ROOT", tmp_path)
    monkeypatch.setattr("app.modules.evidence_evaluation.frozen_inputs.TEST_ROOT", tmp_path)
    dataset = tmp_path / "datasets"
    dataset.mkdir()
    baseline = {"attempt_limit": 3, "stop_on": [], "answer_selection": "LATEST", "file_selection": "ANY_RECORDED"}
    boundary = {"schema_version": "multi-round-boundary-v1", "baseline": baseline,
        "allowed": {"attempt_limit": [1, 3], "stop_on": [[], ["PARTIAL"]],
                    "answer_selection": ["LATEST", "LATEST_SUPPORTED"],
                    "file_selection": ["ANY_RECORDED", "UNRESOLVED_ONLY"]}}
    development = {"schema_version": "multi-round-development-v1", "scope": "DEVELOPMENT_ONLY", "cases": [
        {"case_id": "D001", "attempts": [_attempt("PARTIAL", more=True, answer=True), _attempt("NO_EVIDENCE")]},
        {"case_id": "D002", "attempts": [_attempt("NEEDS_FILE_SELECTION", more=True), _attempt("COMPLETED", answer=True)]},
        {"case_id": "D003", "attempts": [_attempt("NEEDS_FILE_SELECTION", resolved=False)]},
    ]}
    rubric = {"schema_version": "multi-round-rubric-v1", "cases": [
        {"case_id": "D001", "answer_at": 1}, {"case_id": "D002", "needs_file_selection": False},
        {"case_id": "D003", "needs_file_selection": True, "answer_at": None},
    ]}
    paths = {}
    for name, value in (("boundary", boundary), ("development", development), ("rubric", rubric)):
        path = dataset / f"{name}.json"
        path.write_text(json.dumps(value))
        paths[f"{name}_path"] = path
    return {**paths, "output": tmp_path / "experiments/harness-v1/multi-test",
            "authorization": tuning.Authorization(max_total_requests=3)}, baseline


class FakeAdvisor:
    def __init__(self, proposals):
        self.proposals = iter(proposals)
        self.requests = []

    def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
        self.requests.append(user_payload)
        return next(self.proposals), {"input_tokens": 10, "output_tokens": 7}


def _proposal(candidate):
    return {"schema_version": "multi-round-proposal-v1", "decision": "PROPOSE_POLICY" if candidate else "NO_CHANGE",
            "reason": "检查回放后决定是否修改。", "policy": candidate}


def test_bounded_repair_replays_and_preserves_every_round(tmp_path, monkeypatch):
    # 先拒绝越界候选，再用模型选择的候选验证。评分字段和答案预期始终由宿主持有。
    options, baseline = _inputs(tmp_path, monkeypatch)
    check = tuning.tune(**options)
    assert check["requests_used"] == 0 and not options["output"].exists()
    assert check["baseline"]["passed"] == 1
    advisor = FakeAdvisor([_proposal({**baseline, "attempt_limit": 8}),
        _proposal({**baseline, "answer_selection": "LATEST_SUPPORTED", "file_selection": "UNRESOLVED_ONLY"}),
        _proposal(None)])
    result = tuning.tune(**options, live=True, backend=advisor)
    assert [row["stage"] for row in result["rounds"]] == ["REJECTED", "REPLAYED", "NO_CHANGE"]
    assert result["rounds"][1]["score"]["passed"] == 3
    assert result["requests_used"] == 3 and not result["automatically_adopted"]
    assert all("rubric" not in item and "actual" not in json.dumps(item) for item in advisor.requests)
    assert advisor.requests[-1]["history"][-1]["feedback"]["passed"] == 3
    assert tuning.compare(options["output"]) == result
    # 保存的结果被改过后应拒绝比较，防止用手改分数冒充模型通过。
    (options["output"] / "rounds/0002/result.json").write_text("{}")
    with pytest.raises(ValueError, match="MULTI_ROUND_EXPERIMENT_CHANGED"):
        tuning.compare(options["output"])


def test_cannot_extend_real_scope_or_accept_unvalidated_answer(tmp_path, monkeypatch):
    # 即使候选选择保留旧回答，当前范围不清时仍必须请求选择。
    options, baseline = _inputs(tmp_path, monkeypatch)
    written = json.loads(options["development_path"].read_text())["cases"][0]
    written["attempts"][1] = _attempt("NEEDS_FILE_SELECTION", resolved=False)
    case = policy.DevelopmentCase.model_validate(written)
    candidate = policy.Policy.model_validate({**baseline, "answer_selection": "LATEST_SUPPORTED",
                                               "file_selection": "UNRESOLVED_ONLY"})
    assert policy.observe(candidate, case) == {"attempts_used": 2, "answer_at": None, "needs_file_selection": True}
    with pytest.raises(ValueError, match="MULTI_ROUND_SCOPE_UNRESOLVED"):
        policy.Attempt.model_validate(_attempt("NEEDS_FILE_SELECTION", more=True, resolved=False))
    with pytest.raises(ValueError, match="MULTI_ROUND_ANSWER_STATUS_MISMATCH"):
        policy.Attempt.model_validate(_attempt("NO_EVIDENCE", answer=True))
