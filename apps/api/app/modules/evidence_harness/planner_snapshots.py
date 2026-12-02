"""把已完成隔离验收的固定候选登记成可部署的规划快照。"""

from pathlib import Path

from app.core.config import Settings
from app.modules.agent.adaptive_planner import ADAPTIVE_PLANNER_SYSTEM_PROMPT
from app.modules.agent.planner_snapshot import PlannerSnapshot, load_planner_snapshot, snapshot_digest, snapshot_path
from app.modules.evidence_evaluation.frozen_inputs import digest, write_new_json
from app.modules.evidence_harness import feedback as store, holdout_comparison, repair_versions
from app.modules.evidence_harness.optimizer import _directory


def describe(settings: Settings, snapshot_id: str) -> dict:
    """从内容寻址文件校验快照，并返回不含提示正文的身份。"""
    snapshot = load_planner_snapshot(settings.adaptive_planner_snapshot_dir, snapshot_id)
    snapshot.resolve_prompt(ADAPTIVE_PLANNER_SYSTEM_PROMPT, settings.adaptive_planner_schema_version)
    return {"snapshot_id": snapshot.snapshot_id, "prompt_ref": snapshot.prompt_ref,
            "candidate_version": snapshot.candidate_version, "holdout_decision": snapshot.holdout_decision,
            "configured": settings.adaptive_planner_snapshot_id == snapshot_id, "model_calls": 0}


def stage(*, batch_dir: Path, version: str, experiment: Path, settings: Settings) -> dict:
    """重建原候选、复算保留题结果、排他写入。部署选择由环境配置单独管理。"""
    root = Path(settings.adaptive_planner_snapshot_dir).resolve()
    if root == store.TEST_ROOT.resolve() or not root.is_relative_to(store.TEST_ROOT.resolve()):
        raise ValueError("PLANNER_SNAPSHOT_STAGE_OUTSIDE_TEST_ROOT")
    batch_path, experiment = _directory(batch_dir), _directory(experiment)
    report = holdout_comparison.compare(experiment)
    if report.get("stage") != "COMPLETED" or report.get("holdout_evaluated") is not True:
        raise ValueError("PLANNER_SNAPSHOT_HOLDOUT_NOT_VERIFIED")
    meta, _ = store._read(experiment / "experiment.json")
    batch_ref = digest(store._read(batch_path / "integrity.json")[0])
    if (meta.get("batch") != batch_path.relative_to(store.TEST_ROOT).as_posix()
        or meta.get("batch_ref") != batch_ref or meta.get("version") != version or meta.get("source") != "live"):
        raise ValueError("PLANNER_SNAPSHOT_HOLDOUT_CANDIDATE_MISMATCH")
    batch = repair_versions.load_batch(batch_path)
    item = next((v for v in batch["versions"] if v["version"] == version and v["testable"]), None)
    if item is None or report.get("policy_ref") != item["policy_ref"]:
        raise ValueError("PLANNER_SNAPSHOT_CANDIDATE_UNAVAILABLE")
    candidate = item["candidate"]
    snapshot = PlannerSnapshot(
        planner_schema_version="planner-decision-v1",
        base_prompt_ref=snapshot_digest(ADAPTIVE_PLANNER_SYSTEM_PROMPT),
        prompt_ref=item["policy_ref"], instruction=candidate["instruction"], candidate_version=version,
        candidate_batch_ref=batch_ref, holdout_experiment_ref=digest(store._read(experiment / "integrity.json")[0]),
        holdout_decision=report["decision"],
    )
    if snapshot.resolve_prompt(ADAPTIVE_PLANNER_SYSTEM_PROMPT, settings.adaptive_planner_schema_version) != candidate["prompt"]:
        raise ValueError("PLANNER_SNAPSHOT_CANDIDATE_PROMPT_MISMATCH")
    output = snapshot_path(root, snapshot.snapshot_id)
    try:
        write_new_json(output, snapshot.model_dump(mode="json"))
        status = "STAGED"
    except FileExistsError:
        # 重复登记复用同一份有效快照，禁止覆盖或修补已占用的内容地址。
        if load_planner_snapshot(root, snapshot.snapshot_id) != snapshot:
            raise ValueError("PLANNER_SNAPSHOT_ADDRESS_CONFLICT")
        status = "ALREADY_STAGED"
    return {"stage": status, "path": str(output), **describe(settings, snapshot.snapshot_id)}
