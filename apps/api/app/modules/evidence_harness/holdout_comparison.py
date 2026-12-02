"""对冻结保留题测量固定参考与候选，只执行首轮规划。"""

import hashlib
from pathlib import Path
import time

from app.modules.evidence_evaluation.frozen_inputs import digest, write_new_json
from app.modules.evidence_harness import campaign_loop, feedback as store, reference_loop as reference, repair_versions as repair
from app.modules.evidence_harness.executor import ExperimentStopped
from app.modules.evidence_harness.improvement import adaptive_policy as policy, adaptive_validation as validation
from app.modules.evidence_harness.improvement import iteration_comparator as scoring
from app.modules.evidence_harness.improvement.campaign_confirmation import execution_profile
from app.modules.evidence_harness.improvement.executor import run_checks, run_trial
from app.modules.evidence_harness.improvement.isolation import (
    PRE_PLANNER_SNAPSHOT_TRUSTED_REF, canonical_code, file_manifest, probe_sandbox, trusted_code_ref,
)
from app.modules.evidence_harness.improvement.validation_dataset import CaseAnnotation
from app.modules.evidence_harness.optimizer import _directory
from app.modules.evidence_harness.paths import copy_tree
from app.modules.evidence_harness.routing.dataset import load_dataset


VERSION = "frozen-repair-holdout-v1"
PRE_SNAPSHOT_CONTROLLER_REF = "5265db55482beffe9c0e4e987c0664bd436435e36ee98ec717d1a1cb14983ed4"


def _controller_ref():
    return digest([hashlib.sha256(canonical_code(Path(__file__))).hexdigest(), repair.controller_ref()])


def _load_inputs(dataset_path, batch):
    """绑定冻结题目和具体决策，并校验和已知开发集的分离。"""
    path = store._dataset_file(dataset_path)
    manifest_path = store._dataset_file(path.parent / "manifest.json")
    label_path = store._dataset_file(path.parent / "confirmed-annotations.json")
    manifest, manifest_ref = store._read(manifest_path)
    dataset = load_dataset(path)
    labels, labels_ref = store._read(label_path)
    cases_ref = store._read(path)[1]
    if (manifest.get("stage") != "ROUTING_GOLD_FROZEN" or manifest.get("evaluation_scope") != "INITIAL_ROUTING"
        or manifest.get("case_count") != len(dataset.inputs.cases) or manifest.get("frozen_cases_sha256") != cases_ref
        or manifest.get("confirmed_annotations_sha256") != labels_ref
        or manifest.get("frozen_inputs_sha256") != labels.get("inputs_sha256") or labels["inputs_sha256"] != dataset.inputs_sha256
        or manifest.get("frozen_routing_gold_sha256") != labels.get("routing_gold_sha256") or labels["routing_gold_sha256"] != dataset.gold_sha256
        or labels.get("cases_sha256") != digest(labels["cases"])):
        raise ValueError("HOLDOUT_FROZEN_BINDING_INVALID")
    annotations = [CaseAnnotation.model_validate(row) for row in labels["cases"]]
    gold = {g.case_id: g for g in dataset.gold}
    if len(annotations) != len(gold) or {a.case_id for a in annotations} != gold.keys():
        raise ValueError("HOLDOUT_ANNOTATION_COVERAGE_INVALID")
    for label in annotations:
        route_gold = gold[label.case_id]
        if (not label.confirmed or label.split != "HOLDOUT" or not label.family_ids or not label.expected_decision_type
            or label.expected_route != route_gold.expected_route or label.reason != route_gold.reason):
            raise ValueError("HOLDOUT_ANNOTATION_INVALID")

    origin = batch["checked"]
    source_path = store._dataset_file(store.TEST_ROOT / origin["metadata"]["dataset_source"])
    source, source_ref = store._read(source_path)
    if (manifest.get("legacy_frozen_source_sha256") != source_ref or dataset.inputs.catalog_snapshot != origin["inputs"]["catalog"]
        or (dataset.inputs.source == "real") != (batch["metadata"]["source"] == "live")):
        raise ValueError("HOLDOUT_ORIGIN_INVALID")
    legacy = {a["case_id"] for a in source["annotations"] if a["split"] == "HOLDOUT"}
    original = {c["case_id"]: c for c in source["inputs"]["cases"] if c["case_id"] in legacy}
    original_labels = {a["case_id"]: a for a in source["annotations"] if a["case_id"] in legacy}
    current = {c.case_id: c.model_dump(mode="json") for c in dataset.inputs.cases}
    current_labels = {a.case_id: a.model_dump(mode="json") for a in annotations}
    if (any(current.get(k) != v or current_labels.get(k) != original_labels[k] for k, v in original.items())
        or manifest.get("existing_holdout_count") != len(legacy)
        or manifest.get("new_holdout_count") != len(current) - len(legacy) or not current.keys() - legacy):
        raise ValueError("HOLDOUT_LEGACY_SOURCE_CHANGED")

    def identities(row):
        return {d["document_id"] for key in ("attachments", "context_documents") for d in row[key]}

    def identity_sets(rows):
        return ({r["case_id"] for r in rows}, {r["source_run_ref"] for r in rows},
                {" ".join(r["question"].split()).casefold() for r in rows}, set().union(*(identities(r) for r in rows)))

    development = [r.model_dump(mode="json") for r in origin["cases"]]
    dev_families = {f for a in source["annotations"] if a["split"] == "DEVELOPMENT" for f in a["family_ids"]}
    if (any(a & b for a, b in zip(identity_sets(development), identity_sets(current.values()), strict=True))
        or dev_families & {f for a in annotations for f in a.family_ids}):
        raise ValueError("HOLDOUT_DEVELOPMENT_OVERLAP")
    effective = [validation.baseline.effective_case(c, "enabled") for c in dataset.inputs.cases]
    return {"path": path, "dataset_ref": digest([cases_ref, labels_ref, manifest_ref]), "legacy": legacy,
            "cases": effective, "catalog": dataset.inputs.catalog_snapshot,
            "gold": [a.model_dump(include={"case_id", "expected_route", "expected_decision_type"}) for a in annotations]}


def _load(batch_dir, version, dataset_path):
    batch = repair.load_batch(batch_dir)
    item = next((v for v in batch["versions"] if v["version"] == version and v["testable"]), None)
    if item is None:
        raise ValueError("HOLDOUT_VERSION_NOT_TESTABLE")
    return batch, item, _load_inputs(dataset_path, batch)


def check(*, batch_dir, version, dataset_path, output, settings, authorization, source="live",
          provider="openai-compatible", codex_model=None, codex_transport=None, allow_model_profile_change=False):
    """默认验证真实冻结件和实际服务身份，不运行模型或创建实验。"""
    batch, item, data = _load(batch_dir, version, dataset_path)
    auth = repair.Authorization.model_validate(authorization.model_dump())
    if source not in {"live", "fake"} or source != batch["metadata"]["source"] or source == "live" and not settings.llm_enabled:
        raise ValueError("HOLDOUT_SOURCE_INVALID")
    spec, profile = execution_profile(settings, auth, provider, codex_model, codex_transport)
    original_profile = batch["metadata"]["profile"]
    details = validation._profile_details(original_profile, profile, allow_model_profile_change)
    if profile != original_profile and not allow_model_profile_change:
        raise ValueError("HOLDOUT_PROFILE_CHANGE_REQUIRES_AUTHORIZATION")
    trials = 2 * len(data["cases"]) * auth.repetitions
    return {**data, **details, "output": policy.new_output(output), "authorization": auth, "source": source,
        "batch": batch, "item": item, "provider": provider, "backend_spec": spec, "planned_trials": trials,
        "planned_request_upper_bound": 3 * trials}


def _binding(batch, item, data):
    return {"batch": batch["directory"].relative_to(store.TEST_ROOT).as_posix(),
            "batch_ref": digest(store._read(batch["directory"] / "integrity.json")[0]),
            "dataset": data["path"].relative_to(store.TEST_ROOT).as_posix(), "dataset_ref": data["dataset_ref"],
            "version": item["version"], "control": reference._identity(batch["checked"]["reference_candidate"]),
            "candidate": reference._identity(item["candidate"]), "baseline_manifest": batch["metadata"]["baseline_manifest"],
            "holdout_usage": "VALIDATION_ONLY", "evaluation_level": "INITIAL_ROUTING"}


def run(*, backend_factory=None, **options):
    """复用模型账本和隔离执行。题目进入首轮规划，人工标签只在复算时使用。"""
    checked = check(**options)
    auth, output, batch, item = (checked[k] for k in ("authorization", "output", "batch", "item"))
    source = checked["source"]
    if (source == "fake") != (backend_factory is not None):
        raise ValueError("HOLDOUT_BACKEND_SOURCE_INVALID")
    if auth.max_total_requests < checked["planned_trials"]:
        raise ValueError("HOLDOUT_BUDGET_BELOW_TRIAL_COUNT")
    control, candidate = batch["checked"]["reference_candidate"], item["candidate"]
    meta = {**_binding(batch, item, checked), **{k: checked[k] for k in ("source", "provider", "profile", "origin_profile",
        "allow_model_profile_change", "model_changed", "endpoint_changed", "comparison_scope")},
        "schema_version": VERSION, "controller_ref": _controller_ref(), "trusted_code_ref": trusted_code_ref(),
        "authorization": auth.model_dump(), "schedule": validation.schedule(checked["cases"], auth.repetitions)}
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    write_new_json(output / "experiment.json", meta)
    journal = repair.RepairJournal(output, auth, profile_ref=digest(meta["profile"]))
    stage, reason = "COMPLETED", "HOLDOUT_TRIALS_RECORDED"
    try:
        copy_tree(batch["directory"] / "baseline", output / "baseline")
        if file_manifest(output / "baseline") != meta["baseline_manifest"]:
            raise ValueError("HOLDOUT_SOURCE_SNAPSHOT_CHANGED")
        write_new_json(output / "sandbox-checks.json", probe_sandbox(output / "baseline", output, remaining=journal.remaining))
        reference._copies(output, output / "baseline", control, candidate)
        checks = run_checks(output, journal)
        write_new_json(output / "checks.json", checks)
        if checks != policy.expected_checks():
            raise ExperimentStopped("REPAIR_SIMULATION_FAILED")
        cases = {c.case_id: c for c in checked["cases"]}
        for slot in meta["schedule"]:
            reference._verify_copies(output, meta["baseline_manifest"], control, candidate)
            arm, case, repetition = slot["arm"], cases[slot["case_id"]], slot["repetition"]
            selected = control if arm == "control" else candidate
            backend = backend_factory(arm, case, repetition) if backend_factory else repair._backend(checked, options["settings"])
            started = time.monotonic()
            result = run_trial(code=output / arm, scratch=output / "scratch" / f"{arm}-{case.case_id}-{repetition}",
                case=case, catalog=checked["catalog"], journal=journal, backend=backend, round_id=1,
                arm=arm, repetition=repetition, capture_audit=True, adaptive_prompt=selected["prompt"])
            write_new_json(output / "trials" / f"{arm}-{case.case_id}-{repetition}.json", {
                **slot, "case_input_ref": digest(case.model_dump(mode="json")), "result": result,
                "duration_ms": int((time.monotonic() - started) * 1000)})
    except ExperimentStopped as exc:
        stage, reason = "STOPPED", str(exc)
    except KeyboardInterrupt:
        stage, reason = "INTERRUPTED", "USER_INTERRUPTED"
    except Exception:
        stage, reason = "FAILED", "HOLDOUT_EXECUTION_FAILED"
    if journal.elapsed() > auth.max_active_seconds * 1000:
        stage, reason = "STOPPED", "ACTIVE_TIME_BUDGET_EXHAUSTED"
    write_new_json(output / "run-summary.json", {"stage": stage, "stop_reason": reason,
        "active_duration_ms": journal.elapsed(), "requests_used": journal.used})
    write_new_json(output / "integrity.json", file_manifest(output))
    report = compare(output)
    write_new_json(output / "comparison.json", report)
    return report


def _compare(output):
    output = _directory(output)
    if not (output / "integrity.json").exists():
        return {"stage": "UNFINALIZED", "decision": "INCONCLUSIVE"}
    manifest = file_manifest(output)
    for name in ("integrity.json", "comparison.json"):
        manifest.pop(name, None)
    meta = store._read(output / "experiment.json")[0]
    controller = (meta["controller_ref"], meta["trusted_code_ref"])
    if (manifest != store._read(output / "integrity.json")[0] or meta["schema_version"] != VERSION
        or controller not in {(_controller_ref(), trusted_code_ref()), (PRE_SNAPSHOT_CONTROLLER_REF, PRE_PLANNER_SNAPSHOT_TRUSTED_REF)}):
        raise ValueError("HOLDOUT_EXPERIMENT_CHANGED")
    batch, item, data = _load(store.TEST_ROOT / meta["batch"], meta["version"], store.TEST_ROOT / meta["dataset"])
    auth = repair.Authorization.model_validate(meta["authorization"])
    schedule = validation.schedule(data["cases"], auth.repetitions)
    if (meta["source"] != batch["metadata"]["source"] or meta["schedule"] != schedule
        or any(meta[k] != v for k, v in _binding(batch, item, data).items())):
        raise ValueError("HOLDOUT_SOURCE_BINDING_CHANGED")
    scoring._profile(meta, batch["metadata"], auth)
    if meta["profile"] != batch["metadata"]["profile"] and not meta["allow_model_profile_change"]:
        raise ValueError("HOLDOUT_PROFILE_AUTHORIZATION_CHANGED")
    summary = store._read(output / "run-summary.json")[0]
    calls = reference._calls(output, meta, auth)
    repair._status(summary, calls, auth)
    control, candidate = batch["checked"]["reference_candidate"], item["candidate"]
    files = sorted((output / "trials").glob("*.json"))
    checks_path = output / "checks.json"
    checks_ok = checks_path.exists() and store._read(checks_path)[0] == policy.expected_checks()
    if calls or files or checks_ok:
        if not checks_ok or file_manifest(output / "baseline") != meta["baseline_manifest"]:
            raise ValueError("HOLDOUT_PROTECTION_CHECK_CHANGED")
        reference._verify_copies(output, meta["baseline_manifest"], control, candidate)
    records = [store._read(path)[0] for path in files]
    slot_key = lambda r: (r["arm"], r["case_id"], r["repetition"])
    positions = {slot_key(r): i for i, r in enumerate(schedule)}
    recorded_slots = {slot_key(r) for r in records}
    if recorded_slots != {slot_key(r) for r in schedule[:len(records)]}:
        raise ValueError("HOLDOUT_TRIAL_ORDER_CHANGED")
    call_positions = [positions[slot_key(c)] for c in calls if c["role"] == "PLANNER" and c["round_id"] == 1]
    if len(call_positions) != len(calls) or call_positions != sorted(call_positions) or any(i > len(records) for i in call_positions):
        raise ValueError("HOLDOUT_CALL_ORDER_CHANGED")
    complete = len(records) == len(schedule) and checks_ok
    if summary["stage"] == "COMPLETED" and (not complete or summary["stop_reason"] != "HOLDOUT_TRIALS_RECORDED"):
        raise ValueError("HOLDOUT_COMPLETION_CHANGED")
    readable = [c for c in calls if slot_key(c) in recorded_slots]
    score = scoring.score_round(data["cases"], data["gold"], records, readable, data["catalog"],
        control["prompt"], candidate["prompt"], auth.repetitions, checks_ok=checks_ok)
    cohorts = {name: {arm: validation.aggregate([r for r in rows["rows"] if (r["case_id"] in data["legacy"]) == existing])
                      for arm, rows in score["arms"].items()}
               for name, existing in (("EXISTING_HOLDOUT", True), ("NEW_HOLDOUT", False))}
    return {**score, **summary, **campaign_loop.ledger(output), "cohorts": cohorts,
        "decision": score["decision"] if summary["stage"] == "COMPLETED" else "INCONCLUSIVE",
        "model_calls": len(calls) if meta["source"] == "live" else 0, "case_count": len(data["cases"]),
        "policy_ref": candidate["prompt_ref"], "control_policy_ref": control["prompt_ref"],
        "profile": meta["profile"], "holdout_evaluated": complete, "evaluation_scope": "HOLDOUT_ONLY",
        "evaluation_level": "INITIAL_ROUTING", "automatically_adopted": False}


def compare(output):
    """独立复算，不访问模型、候选的可写目录或真实服务。"""
    try:
        return _compare(output)
    except Exception:
        return {"decision": "INVALID_EXPERIMENT", "reason_code": "HOLDOUT_INTEGRITY_FAILED", "automatically_adopted": False}
