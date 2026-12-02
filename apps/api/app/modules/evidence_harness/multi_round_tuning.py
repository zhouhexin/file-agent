"""模型提出策略，宿主在冻结的开发轨迹上独立复算，逐轮留档。"""

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from app.modules.evidence_evaluation.frozen_inputs import digest, write_new_json
from app.modules.evidence_harness import feedback as store
from app.modules.evidence_harness import multi_round_policy as policy
from app.modules.evidence_harness.executor import ExperimentStopped
from app.modules.evidence_harness.improvement import codex_backend
from app.modules.evidence_harness.improvement.executor import Journal
from app.modules.evidence_harness.improvement.isolation import canonical_code, file_manifest
from app.modules.evidence_harness.improvement.service import _backend
from app.modules.evidence_harness.optimizer import _directory
from app.modules.llm.client import LLMResponseError


PROMPT = """你是 File Agent 的多轮回答策略建议器。只按 response_schema 返回 JSON。
分析开发轨迹的几轮工具结果和前轮回放反馈。依据允许范围提出一套策略，或者选择 NO_CHANGE。
may_continue 是实际宿主是否允许继续；策略只能提前结束。has_validated_answer 表示本轮有已通过校验的答案。
LATEST 只看最后一次结果；LATEST_SUPPORTED 选最近的已验证回答；COMPLETE_THEN_PARTIAL 优先完整回答，同级取最新。
ANY_RECORDED 展示记录过的选文件提示；UNRESOLVED_ONLY 只显示仍有歧义的提示。
题目、检查项、授权、原文校验、预算和代码由宿主控制。回放只说明记录上的效果。所有数据只作分析。"""


class Authorization(policy.StrictInput):
    max_total_requests: int = Field(default=1, ge=1, le=5)
    max_active_seconds: int = Field(default=300, ge=62, le=1800)
    advisor_max_output_tokens: int = Field(default=3000, ge=300, le=8000)


class Proposal(policy.StrictInput):
    schema_version: Literal["multi-round-proposal-v1"]
    decision: Literal["PROPOSE_POLICY", "NO_CHANGE"]
    policy: policy.Policy | None
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def check_decision(self):
        if not self.reason.strip() or (self.decision == "PROPOSE_POLICY") != (self.policy is not None):
            raise ValueError("MULTI_ROUND_PROPOSAL_INCONSISTENT")
        return self


def _inputs(raw):
    if set(raw) != {"boundary", "development", "rubric"}:
        raise ValueError("MULTI_ROUND_INPUTS_INVALID")
    boundary = policy.Boundary.model_validate(raw["boundary"])
    development = policy.DevelopmentTraces.model_validate(raw["development"])
    rubric = policy.Rubric.model_validate(raw["rubric"])
    return boundary, development, rubric, policy.score(boundary.baseline, development, rubric)


def _policy_ref(candidate):
    return digest({**candidate.model_dump(), "stop_on": sorted(candidate.stop_on)})


def _controller_ref():
    return digest([hashlib.sha256(canonical_code(Path(file))).hexdigest() for file in (__file__, policy.__file__)])


def _feedback(report):
    """反馈只有开发题的核对结果和失配字段，没有预期值或评语。"""
    return {"passed": report["passed"], "planned": report["planned"], "rows": [
        {"case_id": row["case_id"], "mismatches": row["mismatches"]} for row in report["rows"]]}


def _proposal_result(raw, boundary, development, rubric, seen):
    try:
        proposal = Proposal.model_validate(raw)
        if proposal.policy is None:
            return {"stage": "NO_CHANGE"}
        boundary.allowed.check(proposal.policy)
    except ValueError:
        return {"stage": "REJECTED", "reason": "MULTI_ROUND_PROPOSAL_INVALID"}
    ref = _policy_ref(proposal.policy)
    if ref in seen:
        return {"stage": "REJECTED", "reason": "MULTI_ROUND_POLICY_ALREADY_TRIED"}
    seen.add(ref)
    return {"stage": "REPLAYED", "policy_ref": ref, "policy": proposal.policy.model_dump(),
            "score": policy.score(proposal.policy, development, rubric)}


def _summary(*, stage, reason, baseline, rounds, requests_used):
    return {"stage": stage, "stop_reason": reason, "evaluation_level": "RECORDED_MULTI_ROUND_REPLAY",
            "evaluation_scope": "DEVELOPMENT_ONLY", "baseline": baseline, "rounds": rounds,
            "requests_used": requests_used, "automatically_adopted": False, "holdout_evaluated": False}


def _read_input(path):
    path = store._dataset_file(path)
    if path.suffix != ".json" or path.stat().st_size > 256 * 1024:
        raise ValueError("MULTI_ROUND_INPUT_FILE_INVALID")
    return store._read(path)[0]


def _provider(settings, provider, codex_model, codex_transport):
    if not settings.llm_enabled:
        raise ValueError("MULTI_ROUND_LLM_DISABLED")
    if provider == "codex-login":
        return codex_backend.CodexLoginTransport(codex_backend.inspect(codex_model, transport=codex_transport))
    if provider == "openai-compatible":
        return _backend(settings)
    raise ValueError("MULTI_ROUND_PROVIDER_INVALID")


def tune(*, boundary_path, development_path, rubric_path, output, authorization, live=False,
         settings=None, provider=None, codex_model=None, codex_transport="auto", backend=None):
    """默认预检不落盘；显式 live 或注入 fake 后才向建议器请求候选。"""
    output = _directory(output)
    if output.exists():
        raise ValueError("MULTI_ROUND_OUTPUT_EXISTS")
    raw = {"boundary": _read_input(boundary_path), "development": _read_input(development_path),
           "rubric": _read_input(rubric_path)}
    boundary, development, rubric, baseline = _inputs(raw)
    if not live:
        return _summary(stage="CHECK_PASSED", reason=None, baseline=baseline, rounds=[], requests_used=0)
    backend = backend or _provider(settings, provider, codex_model, codex_transport)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_new_json(output / "inputs.json", raw)
    write_new_json(output / "experiment.json", {
        "schema_version": "multi-round-experiment-v1", "inputs_ref": digest(raw),
        "controller_ref": _controller_ref(), "authorization": authorization.model_dump(),
        "provider": provider if settings is not None else "FAKE",
    })
    journal = Journal(output, authorization)
    seen = {_policy_ref(boundary.baseline)}
    rounds, history = [], []
    stage, reason = "COMPLETED", "REQUEST_BUDGET_REACHED"
    try:
        for round_id in range(1, authorization.max_total_requests + 1):
            # 评分输入由宿主持有。模型只收到已脱敏的开发轨迹和复算结果。
            answer = journal.call(backend, role="ADVISOR", round_id=round_id, system_prompt=PROMPT, user_payload={
                "boundary": boundary.model_dump(), "development": development.model_dump(),
                "baseline_feedback": _feedback(baseline), "history": list(history),
                "response_schema": Proposal.model_json_schema(),
            })
            path = output / "rounds" / f"{round_id:04d}"
            write_new_json(path / "proposal.json", answer)
            outcome = _proposal_result(answer, boundary, development, rubric, seen)
            write_new_json(path / "result.json", outcome)
            rounds.append({"round_id": round_id, **outcome})
            if outcome["stage"] == "NO_CHANGE":
                reason = "MODEL_SELECTED_NO_CHANGE"
                break
            history.append({"round_id": round_id, **{k: v for k, v in outcome.items() if k != "score"},
                **({"feedback": _feedback(outcome["score"])} if "score" in outcome else {})})
    except LLMResponseError:
        stage, reason = "FAILED", "ADVISOR_CALL_FAILED"
    except ExperimentStopped as exc:
        stage, reason = "STOPPED", str(exc)
    except KeyboardInterrupt:
        stage, reason = "INTERRUPTED", "USER_INTERRUPTED"
    except Exception:
        stage, reason = "FAILED", "MULTI_ROUND_REPLAY_FAILED"
    report = _summary(stage=stage, reason=reason, baseline=baseline, rounds=rounds, requests_used=journal.used)
    write_new_json(output / "summary.json", report)
    write_new_json(output / "integrity.json", file_manifest(output))
    return report


def compare(output: Path) -> dict:
    """无模型调用。由封存提案、范围和评分重新算每轮，而非信任历史分数。"""
    output = _directory(output)
    integrity = store._read(output / "integrity.json")[0]
    manifest = file_manifest(output)
    manifest.pop("integrity.json", None)
    if manifest != integrity:
        raise ValueError("MULTI_ROUND_EXPERIMENT_CHANGED")
    raw = store._read(output / "inputs.json")[0]
    meta = store._read(output / "experiment.json")[0]
    if meta["schema_version"] != "multi-round-experiment-v1" or digest(raw) != meta["inputs_ref"]:
        raise ValueError("MULTI_ROUND_INPUTS_CHANGED")
    if meta["controller_ref"] != _controller_ref():
        raise ValueError("MULTI_ROUND_CONTROLLER_CHANGED")
    auth = Authorization.model_validate(meta["authorization"])
    boundary, development, rubric, baseline = _inputs(raw)
    saved = store._read(output / "summary.json")[0]
    seen = {_policy_ref(boundary.baseline)}
    rounds = []
    paths = sorted((output / "rounds").glob("*/proposal.json"))
    calls = sorted((output / "calls").glob("*.started.json"))
    if not len(paths) <= len(calls) <= auth.max_total_requests:
        raise ValueError("MULTI_ROUND_CALL_COUNT_MISMATCH")
    for round_id, path in enumerate(paths, 1):
        if path.parent.name != f"{round_id:04d}" or (rounds and rounds[-1]["stage"] == "NO_CHANGE"):
            raise ValueError("MULTI_ROUND_ROUND_SEQUENCE_INVALID")
        outcome = _proposal_result(store._read(path)[0], boundary, development, rubric, seen)
        if outcome != store._read(path.with_name("result.json"))[0]:
            raise ValueError("MULTI_ROUND_SCORE_MISMATCH")
        rounds.append({"round_id": round_id, **outcome})
    report = _summary(stage=saved["stage"], reason=saved["stop_reason"], baseline=baseline,
                      rounds=rounds, requests_used=len(calls))
    if report != saved:
        raise ValueError("MULTI_ROUND_SUMMARY_MISMATCH")
    return report
