"""从已完成开发复测重建建议反馈，不采信手写成绩，不向建议器泄漏Gold。"""

from contextvars import ContextVar

from app.modules.evidence_evaluation.frozen_inputs import digest
from app.modules.evidence_harness import feedback as store
from app.modules.evidence_harness.optimizer import _directory
from app.modules.evidence_harness.improvement.planning_diagnosis import feedback_packet, parameter_diagnostics

_STACK = ContextVar("repair_feedback_sources", default=())


def latest_context(data):
    """只读重验有限来源链；引用源、版本、输入与Profile均绑定原封存记录。"""
    from app.modules.evidence_harness import repair_versions as repair
    source = _directory(store.TEST_ROOT / data["repair_test_source"])
    stack = _STACK.get()
    if source in stack or len(stack) >= 4:
        raise ValueError("REPAIR_FEEDBACK_SOURCE_CYCLE_OR_DEPTH")
    token = _STACK.set((*stack, source))
    try:
        if store._read(source / "integrity.json")[1] != data["source_integrity_sha256"]:
            raise ValueError("REPAIR_FEEDBACK_SOURCE_CHANGED")
        report = repair._compare(source)
        if (report.get("stage") != "COMPLETED" or report.get("phase") != "TEST"
                or report.get("evaluation_scope") != "DEVELOPMENT_ONLY" or report.get("holdout_evaluated") is not False):
            raise ValueError("REPAIR_FEEDBACK_COMPLETED_DEVELOPMENT_REQUIRED")
        identity = data["version"]
        selected = next((v for v in report["versions"] if v["version"] == identity), None)
        if not selected or selected["status"] != "COMPLETED":
            raise ValueError("REPAIR_FEEDBACK_VERSION_NOT_COMPLETED")
        meta = store._read(source / "experiment.json")[0]
        batch = repair.load_batch(store.TEST_ROOT / meta["batch"])
        checked = batch["checked"]
        candidate = next(v for v in batch["versions"] if v["version"] == identity)["candidate"]
        records = [store._read(p)[0] for p in sorted((source / "versions" / identity / "trials").glob("*.json"))]
        calls = [store._read(p)[0] for p in sorted((source / "calls").glob("*.finished.json")) if store._read(p)[0]["case_id"] in {c.case_id for c in checked["cases"]}]
        score = selected["score"]
        packet = feedback_packet(checked["cases"], records, score["rows"], calls)
        details = []
        for record in records:
            steps = ((record["result"].get("plan") or {}).get("tool_plan") or {}).get("steps") or []
            for error in parameter_diagnostics(record["result"]):
                value = steps[error["step_index"]].get("input") or {}
                try:
                    for part in error.get("field_path", []):
                        value = value[part]
                except (KeyError, IndexError, TypeError):
                    value = None
                details.append({"case_ref": digest(record["case_id"]), "arm": record["arm"],
                                "repetition": record["repetition"], **error,
                                "actual_length": len(value) if isinstance(value, (str, list)) else None})
        return {"feedback": packet, "parameter_observations": details,
                "candidate_instruction": candidate["instruction"], "policy_ref": selected["policy_ref"],
                "development_inputs_ref": meta["development_inputs_ref"], "development_gold_ref": meta["development_gold_ref"],
                "profile": meta["profile"], "baseline_manifest": meta["baseline_manifest"],
                "history_entry": {"origin": "VERIFIED_REPAIR_TEST_DEVELOPMENT", "policy_ref": selected["policy_ref"],
                                  "decision": score["decision"], "arms": {a: {k: score["arms"][a][k] for k in ("correct", "planned")} for a in ("control", "candidate")}},
                "recorded": {"calls": calls, "trials": [r["result"] for r in records]}}
    finally:
        _STACK.reset(token)
