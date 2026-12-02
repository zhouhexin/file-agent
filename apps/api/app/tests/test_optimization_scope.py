"""优化范围审计验收：不删固定失败、不重判旧成绩，阻塞时不发起模型请求。"""

from copy import deepcopy
import json
from types import SimpleNamespace
import sys

import pytest

from app.modules.evidence_evaluation.frozen_inputs import digest
from app.modules.evidence_harness import optimization_scope as scope


def origin():
    """构造两组开发观察，固定分支与可修改分支共同保留在完整分母。"""
    items = []
    for cid, mode in [("editable", "ADAPTIVE"), ("fixed", "PREFLIGHT")]:
        for arm in ["control", "candidate"]:
            items.append({"case_ref": digest(cid), "arm": arm, "repetition": 1,
                          "effective_mode": mode, "task_outcome": "INCORRECT",
                          "optimization_scope": "OUTSIDE_PROMPT_POLICY" if mode == "PREFLIGHT" else "PROMPT_POLICY_UNVERIFIED"})
    return {"cases": [SimpleNamespace(case_id=c) for c in ["editable", "fixed"]],
            "feedback": {"split": "DEVELOPMENT", "holdout_usage": "NOT_READ_BY_ADVISOR", "items": items},
            "metadata": {"authorization": {"repetitions": 1}}, "source_ref": "a" * 64,
            "inputs": {"cases": ["editable", "fixed"]}, "gold": {"private": "NEVER_RETURN_GOLD"},
            "history": [{"arms": {a: {"correct": 0, "planned": 2} for a in ["control", "candidate"]}}]}


@pytest.mark.parametrize("outcome", ["CORRECT", "INCORRECT"])
def test_fixed_case_blocks_even_if_current_output_is_correct(outcome):
    """固定分支不能仅因这次碰巧正确就声称提示候选完整可评估。"""
    data = origin()
    for item in data["feedback"]["items"]:
        if item["effective_mode"] == "PREFLIGHT":
            item["task_outcome"] = outcome
    before = deepcopy(data["feedback"])
    report = scope.assess(data)
    assert report["stage"] == "SCOPE_BLOCKED" and report["fixed_host_case_ids"] == ["fixed"]
    assert report["case_count"] == report["full_task_acceptance"]["case_count"] == 2
    assert report["prompt_reached_case_count"] == 1
    assert report["cases"][1]["source_outcomes"] == {outcome: 2}
    assert data["feedback"] == before and "NEVER_RETURN_GOLD" not in json.dumps(report)
    assert not report["research_scope"]["acceptance_passed"] and not report["automatically_adopted"]


@pytest.mark.parametrize("kind", ["missing", "mixed", "fallback", "unverified_marker"])
def test_incomplete_or_fallback_observations_are_never_silently_excluded(kind):
    """只有完整一致的固定分支才被确认；其他情况不能借失败缩小分母。"""
    data = origin()
    items = data["feedback"]["items"]
    if kind == "missing":
        items.pop()
    elif kind == "mixed":
        items[-1]["effective_mode"] = "ADAPTIVE"
    elif kind == "fallback":
        items[-2]["effective_mode"] = items[-1]["effective_mode"] = "LEGACY"
    else:
        items[-1]["optimization_scope"] = "UNKNOWN"
    report = scope.assess(data)
    assert not report["fixed_host_case_ids"] and report["unverified_case_ids"] == ["fixed"]
    assert report["case_count"] == 2 and not report["launch_allowed"]


def test_prompt_errors_remain_in_research_scope():
    """普通提示调用失败不应被自动认定为固定范围并从研究中排除。"""
    data = origin()
    for item in data["feedback"]["items"]:
        item.update(effective_mode="ADAPTIVE", optimization_scope="PROMPT_POLICY_UNVERIFIED")
    data["feedback"]["items"][-1]["effective_mode"] = "LEGACY"
    report = scope.assess(data)
    assert report["stage"] == "SCOPE_ALIGNED" and report["prompt_reached_case_count"] == 2
    assert report["full_task_acceptance"]["source_development_results"]["candidate"]["correct"] == 0


@pytest.mark.parametrize("kind", ["holdout", "unknown", "duplicate", "out_of_range"])
def test_untrusted_or_cross_split_observations_are_rejected(kind):
    """保留题、未知对象和重复观察不得被混入范围审计。"""
    data = origin()
    if kind == "holdout": data["feedback"]["split"] = "HOLDOUT"
    elif kind == "unknown": data["feedback"]["items"][0]["case_ref"] = "b" * 64
    elif kind == "duplicate": data["feedback"]["items"].append(deepcopy(data["feedback"]["items"][0]))
    else: data["feedback"]["items"][0]["repetition"] = 2
    with pytest.raises(ValueError, match="OPTIMIZATION_SCOPE_"):
        scope.assess(data)


def test_audit_defaults_readonly_and_writes_only_new_external_directory(tmp_path, monkeypatch):
    """审计可另存但不能改封存源、覆盖旧报告或写入源目录内部。"""
    data = origin()
    data["directory"] = tmp_path / "source"
    data["directory"].mkdir()
    monkeypatch.setattr(scope.iteration, "load_source", lambda source: data)
    monkeypatch.setattr(scope, "_directory", lambda path: path)
    report = scope.audit(data["directory"])
    assert not list(data["directory"].iterdir())
    output = tmp_path / "audit"
    assert scope.audit(data["directory"], output) == report
    assert json.loads((output / "scope.json").read_text()) == report
    with pytest.raises(FileExistsError): scope.audit(data["directory"], output)
    with pytest.raises(ValueError, match="INSIDE_SOURCE"):
        scope.audit(data["directory"], data["directory"] / "bad")


def test_audit_uses_real_experiment_path_boundary(tmp_path, monkeypatch):
    """真实目录校验必须接受新实验目录，拒绝datasets和测试根外输出。"""
    from app.modules.evidence_harness import optimizer
    monkeypatch.setattr(optimizer.store, "TEST_ROOT", tmp_path)
    data = origin()
    data["directory"] = tmp_path / "experiments/harness-v1/source"
    monkeypatch.setattr(scope.iteration, "load_source", lambda source: data)
    output = tmp_path / "experiments/harness-v1/audit"
    scope.audit(data["directory"], output)
    assert (output / "scope.json").is_file()
    with pytest.raises(ValueError, match="OUTSIDE_TEST_ROOT"):
        scope.audit(data["directory"], tmp_path / "datasets/not-an-experiment")


def test_scope_for_startup_reloads_verified_c_instead_of_partial_history(monkeypatch):
    """历史中少量失败不能改变研究范围，启动检查始终用已核验原C来源。"""
    seen = []
    def reload_source(directory):
        """记录重验来源，候选自报的反馈不能参与固定分支认定。"""
        seen.append(directory)
        return origin()
    monkeypatch.setattr(scope.iteration, "load_source", reload_source)
    report = scope.for_checked({"directory": "original-c", "feedback": {"items": []}})
    assert seen == ["original-c"] and report["fixed_host_case_ids"] == ["fixed"]


def test_aligned_cli_live_still_reaches_original_runner(tmp_path, monkeypatch, capsys):
    """范围已对齐时仍走原执行器，守卫不能让所有实验无条件停止。"""
    from app.scripts import evidence_harness as cli
    from app.modules.evidence_harness import campaign_loop
    calls = []
    monkeypatch.setattr(campaign_loop, "check", lambda **kw: {})
    monkeypatch.setattr(scope, "for_checked", lambda checked: {"launch_allowed": True})
    monkeypatch.setattr(scope, "for_source", lambda *args: {"launch_allowed": True})
    def run(**kwargs):
        """只替代执行器以证明接线，不调用真实模型。"""
        calls.append(kwargs)
        return {"stage": "FAKE_EXECUTED", "model_calls": 0}
    monkeypatch.setattr(campaign_loop, "run", run)
    monkeypatch.setattr(sys, "argv", ["harness", "campaign-loop", "--source", str(tmp_path / "source"),
                        "--output", str(tmp_path / "output"), "--max-requests", "100", "--live"])
    cli.main()
    assert len(calls) == 1 and json.loads(capsys.readouterr().out)["stage"] == "FAKE_EXECUTED"


@pytest.mark.parametrize("action", ["campaign-run", "campaign-loop", "adaptive-iterate"])
@pytest.mark.parametrize("live", [False, True])
def test_cli_blocks_before_runner_and_creating_experiment(action, live, tmp_path, monkeypatch, capsys):
    """CLI默认和live均清楚报告阻塞，绝不调用执行器或创建付费实验目录。"""
    from app.scripts import evidence_harness as cli
    from app.modules.evidence_harness import campaign_loop
    from app.modules.evidence_harness.improvement import campaign, adaptive_iteration
    checker_owner = {"campaign-run": campaign, "campaign-loop": campaign_loop, "adaptive-iterate": adaptive_iteration}[action]
    monkeypatch.setattr(checker_owner, "check", lambda **kw: {})
    def forbidden(**kw):
        """若调用runner，说明CLI守卫没有守住付费边界。"""
        pytest.fail("范围阻塞时不得调用runner")
    monkeypatch.setattr(checker_owner, "run", forbidden)
    monkeypatch.setattr(scope, "for_checked", lambda checked: scope.assess(origin()))
    monkeypatch.setattr(scope, "for_source", lambda *args: scope.assess(origin()))
    output = tmp_path / "must-not-exist"
    monkeypatch.setattr(sys, "argv", ["harness", action, "--source", str(tmp_path / "source"),
                        "--output", str(output), "--max-requests", "100"] + (["--live"] if live else []))
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["stage"] == "SCOPE_BLOCKED" and report["model_calls"] == 0
    assert report["live_requested"] == live and not output.exists()
