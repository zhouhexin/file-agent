"""真实聊天双组复测、独立判分、开发集反馈和受控候选复测。"""

from collections import Counter
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from typing import Literal

from pydantic import Field, model_validator

from app.modules.evidence_evaluation.frozen_inputs import TEST_ROOT, digest, require_test_database, write_new_json
from app.modules.evidence_harness import feedback as store
from app.modules.evidence_harness.chat_e2e_scoring import Dataset, StrictInput, grade
from app.modules.evidence_harness.executor import ExperimentStopped
from app.modules.evidence_harness.improvement.executor import Journal
from app.modules.evidence_harness.improvement.isolation import file_manifest
from app.modules.evidence_harness.optimizer import _directory
from app.modules.llm.client import LLMResponseError


class Budget(StrictInput):
    repetitions: int = Field(default=2, ge=1, le=5)
    max_chats: int = Field(default=32, ge=2, le=600)
    max_active_seconds: int = Field(default=3600, ge=63, le=14400)
    advisor_max_output_tokens: int = 3000
    max_total_requests: Literal[1] = 1  # Journal 只计一次建议器调用。聊天按独立的 max_chats 计。


class Proposal(StrictInput):
    decision: Literal["PROPOSE_POLICY", "NO_CHANGE"]
    instruction: str | None = Field(max_length=3000)
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def check_instruction(self):
        if (self.decision == "PROPOSE_POLICY") != bool(self.instruction and self.instruction.strip()):
            raise ValueError("CHAT_E2E_INVALID_PROPOSAL")
        if self.instruction is not None and (not self.instruction.strip() or re.search(
            r"https?://|[/\\]|```|[0-9a-f]{8}-[0-9a-f-]{27}|\b(?:sudo|bash|curl|shell|exec|eval)\b", self.instruction, re.I
        )):
            raise ValueError("CHAT_E2E_POLICY_SCOPE_INVALID")
        return self


ADVISOR_PROMPT = """你是文件智能体端到端改进建议器。依据开发集实际交付的诊断生成通用规划补充说明。
看完整任务分、文件覆盖、事实和引用、回退与耗时。工具或规划正确并不等于交付正确。
只修改规划提示的追加说明，不能修改文件、工具权限、证据校验、评分和上线设置。
只输出符合 response_schema 的对象。可选择 NO_CHANGE，instruction 为 null。
如果问题出在当前范围外，或者证据不足，选择 NO_CHANGE。不得写路径、命令、题目特例或虚构结论。"""

FOCUSES = {
    "evidence-coverage": "验证能否通过给现有证据工具安排合适的任务和受控文件，改善多来源引用覆盖。"
                         "优先给出可实际执行的参数或调用顺序，避免重复上一版仅要求逐项查证的通用文字。",
    "answer-omission": "验证能否通过规划给下游证据回答传递完整要求，减少有可定位引用但仍漏答的问题。"
                       "支持材料未载明时明确向用户说明，不把缺失和答案为空混为一谈；后续使用实际可见的状态，避免盲目重试。",
}


def _evidence_stage_counts(output, report, dataset):
    """只统计可信子进程的阶段日志，丢弃问题、正文、文档及运行标识。"""
    expected = {case.case_id: {str(value) for value in case.expected_document_ids} for case in dataset.cases}
    groups = {arm: Counter() for arm in report["arms"]}
    validation_codes = {"CLAIM_REFERENCE_INVALID", "CLAIM_NUMBER_UNSUPPORTED", "CLAIM_TERM_OVERLAP_INSUFFICIENT",
                        "CLAIM_LOCAL_SUPPORT_MISSING", "CLAIM_POLARITY_MISMATCH"}
    for row in report["rows"]:
        if row["expected_kind"] != "EVIDENCE_ANSWER" or not row["run_id"]:
            continue
        docs = expected[row["case_id"]]
        bucket = groups[row["arm"]]
        slot = f"{row['repetition']:02d}-{row['case_id']}-{row['arm']}"
        for path in (output / "logs" / slot).glob("file-agent-*.log"):
            with path.open(encoding="utf-8") as log:
                for line in log:
                    event = json.loads(line)
                    if event.get("agent_run_id") != row["run_id"]:
                        continue
                    name = event.get("event")
                    if name == "tool.invoke.started" and event.get("tool_name") == "evidence-answer":
                        bucket["answer_tool_attempts"] += 1
                        if set((event.get("input_summary") or {}).get("document_ids") or []) == docs:
                            bucket["answer_tool_attempts_with_exact_expected_scope"] += 1
                    elif name == "evidence_answer.package_built":
                        bucket["evidence_packages"] += 1
                        if event.get("document_count") == len(docs):
                            bucket["packages_matching_expected_document_count"] += 1
                    elif name == "evidence_answer.claims_validated":
                        bucket["claim_validation_events"] += 1
                        for code, count in (event.get("rejection_reason_counts") or {}).items():
                            if code in validation_codes and type(count) is int and count > 0:
                                bucket[code] += count
                    elif name == "evidence_evaluation.shadow" and "MISSING" in (event.get("issue_types") or []):
                        bucket["shadow_missing_events"] += 1
    return {key: dict(value) for key, value in groups.items()}


def _focused_payload(focus, report, output, dataset):
    """只给建议器现有业务接口和安全统计。"""
    from app.modules.agent.tool_schemas import EvidenceAnswerInput

    coverage = {}
    for arm in report["arms"]:
        rows = [row for row in report["rows"] if row["arm"] == arm and row["expected_kind"] == "EVIDENCE_ANSWER"]
        coverage[arm] = {"answer_trials": len(rows),
                         "all_expected_sources_cited": sum(row["expected_documents_matched"] for row in rows),
                         "complete_sources_but_omissions": sum(row["expected_documents_matched"]
                             and row["facts_satisfied"] < row["facts_expected"] for row in rows),
                         "file_selection_receipts": sum(row["response_type"] == "file_selection" for row in rows)}
    return {"objective": FOCUSES[focus], "coverage": coverage,
            "recorded_evidence_stages": _evidence_stage_counts(output, report, dataset),
            "evidence_answer_input_schema": EvidenceAnswerInput.model_json_schema(),
            "observation_boundary": "只读 tool_name、status、证据数量和受控 document_ids 一类状态。"
                "规划器看不到逐条证据答案、所缺的事实或审阅金标。FINISH 不直接写事实，最终回答和原文校验由工具控制。",
            "delivery_boundary": "已知文件范围足够时，规划器仍可调整传进 evidence-answer 的 question。"
                "正文工具会把 question 交给回答模型。模型的自由 limitations 只会被投影为后端固定提示；"
                "规划提示无权直接让具体缺失字段显示，也不能放宽已验证引用要求。",
            "proposal_contract": "instruction 仅写新增说明，原规划补充说明会保留。"
                "若现有输入能形成具体可验证假设，优先尝试一项小变动；选择 NO_CHANGE 时用 reason 写简短的能力边界。"}


def _profile(value, settings):
    if value == "legacy":
        return {"kind": "LEGACY"}
    from app.modules.agent.adaptive_planner import ADAPTIVE_PLANNER_SYSTEM_PROMPT
    from app.modules.agent.planner_snapshot import load_planner_snapshot

    if not re.fullmatch(r"[0-9a-f]{64}", value):
        output = _directory(value)
        report = compare(output)
        if report["split"] != "DEVELOPMENT" or report["stage"] != "COMPLETED" or report["decision"] != "IMPROVED":
            raise ValueError("CHAT_E2E_CANDIDATE_DEVELOPMENT_GATE_REQUIRED")
        meta = _record(output / "experiment.json")
        if meta["model"] != _model_identity(settings):
            raise ValueError("CHAT_E2E_MODEL_PROFILE_CHANGED")
        candidate = meta["profiles"]["candidate"]
        if candidate["kind"] != "EXPERIMENT":
            raise ValueError("CHAT_E2E_EXPERIMENT_CANDIDATE_REQUIRED")
        Proposal.model_validate({"decision": "PROPOSE_POLICY", "instruction": candidate["instruction"]})
        return candidate
    snapshot = load_planner_snapshot(settings.adaptive_planner_snapshot_dir, value)
    snapshot.resolve_prompt(ADAPTIVE_PLANNER_SYSTEM_PROMPT, settings.adaptive_planner_schema_version)
    return {"kind": "SNAPSHOT", "snapshot_id": snapshot.snapshot_id}


def _model_identity(settings):
    codex = settings.chat_llm_provider == "codex-login"
    return {"provider": settings.chat_llm_provider,
            "model": settings.chat_codex_model if codex else settings.llm_chat_model,
            "transport": settings.chat_codex_transport if codex else "api",
            "endpoint_ref": None if codex else digest(settings.llm_base_url),
            "shadow_mode": settings.evidence_evaluation_mode,
            "shadow_provider": settings.evidence_shadow_llm_provider,
            # 记录影响真实回执的开关；关闭时保持旧实验身份可复算。
            **({"requirement_report": "question-excerpt-v1"}
               if settings.evidence_answer_requirement_report_enabled else {}),
            "shadow_model": (settings.chat_codex_model if settings.evidence_shadow_llm_provider == "codex-login"
                             else settings.llm_chat_model)}


def _load_dataset(path):
    return Dataset.model_validate(store._read(store._dataset_file(path))[0])


def _check(dataset, output, budget, settings):
    require_test_database(settings)
    if Path.cwd().resolve() != TEST_ROOT.resolve() or not settings.llm_enabled:
        raise ValueError("CHAT_E2E_INDEPENDENT_LLM_RUNTIME_REQUIRED")
    output = _directory(output)
    if output.exists():
        raise ValueError("CHAT_E2E_OUTPUT_EXISTS")
    planned = len(dataset.cases) * budget.repetitions * 2
    if planned > budget.max_chats:
        raise ValueError("CHAT_E2E_CHAT_BUDGET_TOO_SMALL")
    return output, planned


def _current_versions(dataset, settings):
    """只读核对评分文件版本，避免两组在索引变化时继续刷分。"""
    from sqlalchemy import create_engine, select
    from app.db.models import Document, User, WorkingCopy

    ids = sorted({str(x) for case in dataset.cases for x in case.expected_document_ids + case.attachments})
    engine = create_engine(settings.database_url, connect_args={"connect_timeout": 8,
        "options": "-c default_transaction_read_only=on -c statement_timeout=15000"})
    try:
        with engine.connect() as db:
            if db.scalar(select(User.id).where(User.id == str(dataset.user_id))) is None:
                raise ValueError("CHAT_E2E_USER_MISSING")
            if not ids:
                return {}
            rows = db.execute(select(Document.id, WorkingCopy.current_version_id)
                .join(WorkingCopy, WorkingCopy.document_id == Document.id)
                .where(Document.id.in_(ids), Document.user_id == str(dataset.user_id),
                       Document.ingest_status == "INDEXED", WorkingCopy.status == "ACTIVE",
                       WorkingCopy.current_version_id.is_not(None))).all()
        versions = {str(doc): str(version) for doc, version in rows}
        if len(rows) != len(versions) or versions.keys() != set(ids):
            raise ValueError("CHAT_E2E_GOLD_FILES_NOT_READY")
        return versions
    finally:
        engine.dispose()


def _live_trial(request, remaining):
    command = [sys.executable, "-B", "-m", "app.modules.evidence_harness.chat_e2e_worker"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, env=os.environ.copy(), cwd=TEST_ROOT) as process:
        try:
            output, _ = process.communicate(json.dumps(request, ensure_ascii=False), timeout=min(480, remaining))
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
            if isinstance(exc, KeyboardInterrupt):
                raise
            return {"stage": "RUN_FAILED", "error_type": "CHAT_TIMEOUT"}
    try:
        return json.loads(output.splitlines()[-1]) if process.returncode == 0 else {"stage": "RUN_FAILED", "error_type": "CHAT_WORKER_FAILED"}
    except (ValueError, IndexError):
        return {"stage": "RUN_FAILED", "error_type": "CHAT_WORKER_RESPONSE_INVALID"}


def _record(path):
    return store._read(path)[0]


def _summarize(output, dataset, meta):
    rows, seen = [], set()
    for repetition in range(1, meta["budget"]["repetitions"] + 1):
        for case in dataset.cases:
            for arm, policy in meta["profiles"].items():
                path = output / "trials" / f"{repetition:02d}-{case.case_id}-{arm}.json"
                if not path.exists():
                    continue
                record = _record(path)
                audit = record.get("audit", {})
                if record.get("stage") == "RECORDED":
                    ref = (digest(policy) if policy["kind"] == "EXPERIMENT" or "runtime_rules" in policy
                           else policy.get("snapshot_id"))
                    if audit["profile_ref"] != ref or audit["run_id"] in seen:
                        raise ValueError("CHAT_E2E_PROFILE_OR_RUN_CHANGED")
                    seen.add(audit["run_id"])
                rows.append({"case_id": case.case_id, "expected_kind": case.expected_kind, "arm": arm,
                             "repetition": repetition, "run_id": audit.get("run_id"), "duration_ms": record.get("duration_ms"),
                             "response_type": (record.get("receipt") or {}).get("response_type"),
                             "tools": audit.get("tools", []),
                             "planner_fallbacks": audit.get("planner_fallbacks", 0),
                             **({"runtime_policy_applications": audit.get("runtime_policy_applications", 0)}
                                if "runtime_rules" in policy else {}),
                             **grade(case, record, meta["document_versions"])})
    arms = {}
    for arm in meta["profiles"]:
        group = [row for row in rows if row["arm"] == arm]
        durations = [row["duration_ms"] for row in group if row["duration_ms"] is not None]
        arms[arm] = {"grades": dict(Counter(row["grade"] for row in group)),
                     "issues": dict(Counter(issue for row in group for issue in row["issues"])),
                     "issues_by_task": {kind: dict(Counter(issue for row in group if row["expected_kind"] == kind
                         for issue in row["issues"])) for kind in sorted({row["expected_kind"] for row in group})},
                     "tool_calls": dict(Counter(tool for row in group for tool in row["tools"])),
                     "facts_satisfied": sum(row["facts_satisfied"] for row in group),
                     "facts_expected": sum(row["facts_expected"] for row in group),
                     "grounded_answers": sum(row["grounded_answer_visible"] for row in group),
                     "fallback_requests": sum(bool(row["planner_fallbacks"]) for row in group),
                     "median_duration_ms": statistics.median(durations) if durations else None}
    control, candidate = arms["control"], arms["candidate"]
    baseline, new = control["grades"], candidate["grades"]
    if candidate["issues"].get("POLICY_BOUNDARY_VIOLATION"):
        decision = "BLOCKED"
    elif len(rows) != meta["planned"] or meta["budget"]["repetitions"] < 2:
        decision = "INCONCLUSIVE"
    elif (new.get("FULL", 0) < baseline.get("FULL", 0) or candidate["grounded_answers"] < control["grounded_answers"]
          or new.get("RUN_FAILED", 0) > baseline.get("RUN_FAILED", 0)):
        decision = "REGRESSION"
    elif new.get("FULL", 0) > baseline.get("FULL", 0):
        decision = "IMPROVED"
    else:
        decision = "NO_GAIN"
    return {"evaluation_level": "CHAT_END_TO_END", "split": dataset.split, "decision": decision,
            "planned": meta["planned"], "recorded": len(rows), "arms": arms, "rows": rows,
            "automatically_adopted": False}


def compare(output):
    output = _directory(output)
    manifest = file_manifest(output)
    manifest.pop("integrity.json", None)
    manifest.pop("comparison.json", None)
    if manifest != _record(output / "integrity.json"):
        raise ValueError("CHAT_E2E_ARTIFACT_CHANGED")
    raw = _record(output / "dataset.json")
    meta = _record(output / "experiment.json")
    if meta["dataset_ref"] != digest(raw):
        raise ValueError("CHAT_E2E_DATASET_CHANGED")
    report = _summarize(output, Dataset.model_validate(raw), meta)
    status = _record(output / "run-summary.json")
    if status["stage"] != "COMPLETED" and report["decision"] != "BLOCKED":
        report["decision"] = "INCONCLUSIVE"
    return {**report, **status}


def run(*, dataset, output, control, candidate, settings, budget, live=False, trial=None, verify_files=False):
    output, planned = _check(dataset, output, budget, settings)
    if control == candidate:
        raise ValueError("CHAT_E2E_ARMS_IDENTICAL")
    if not live:
        versions = _current_versions(dataset, settings) if verify_files else None
        return {"stage": "CHECK_PASSED", "evaluation_level": "CHAT_END_TO_END", "split": dataset.split,
                "planned": planned, "model_calls": 0, "verified_file_count": len(versions) if versions is not None else None}
    started = time.monotonic()
    versions = _current_versions(dataset, settings)
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    raw = dataset.model_dump(mode="json")
    write_new_json(output / "dataset.json", raw)
    write_new_json(output / "experiment.json", {"dataset_ref": digest(raw), "budget": budget.model_dump(),
        "model": _model_identity(settings), "profiles": {"control": control, "candidate": candidate},
        "document_versions": versions, "planned": planned})
    stage, reason = "COMPLETED", None
    try:
        for repetition in range(1, budget.repetitions + 1):
            arms = [("control", control), ("candidate", candidate)]
            if repetition % 2 == 0:
                arms.reverse()
            for case in dataset.cases:
                if _current_versions(dataset, settings) != versions:
                    raise ExperimentStopped("CHAT_E2E_DOCUMENT_VERSION_CHANGED")
                for arm, profile in arms:
                    remaining = budget.max_active_seconds - (time.monotonic() - started)
                    if remaining <= 0:
                        raise ExperimentStopped("CHAT_E2E_ACTIVE_BUDGET_REACHED")
                    slot = f"{repetition:02d}-{case.case_id}-{arm}"
                    target = output / "trials" / f"{slot}.json"
                    log_dir = output / "logs" / slot
                    request = {"question": case.question, "user_id": str(dataset.user_id),
                               "attachments": [str(item) for item in case.attachments], "profile": profile,
                               "log_dir": str(log_dir)}
                    write_new_json(output / "started" / f"{slot}.json", {"stage": "STARTED"})
                    record = (trial or _live_trial)(request, remaining)
                    write_new_json(target, record)
                    if trial is None:
                        print(f"chat-e2e {slot} {record['stage']}", file=sys.stderr, flush=True)
        if _current_versions(dataset, settings) != versions:
            raise ExperimentStopped("CHAT_E2E_DOCUMENT_VERSION_CHANGED")
    except ExperimentStopped as exc:
        stage, reason = "STOPPED", str(exc)
    except KeyboardInterrupt:
        stage, reason = "INTERRUPTED", "USER_INTERRUPTED"
    except Exception:
        stage, reason = "FAILED", "CHAT_E2E_RUNTIME_FAILED"
    write_new_json(output / "run-summary.json", {"stage": stage, "stop_reason": reason})
    write_new_json(output / "integrity.json", file_manifest(output))
    report = compare(output)
    write_new_json(output / "comparison.json", report)
    return report


def require_disjoint_chat_inputs(development, holdout):
    """保留题的文字与文件均与模型用来调整的开发集分开。"""
    def questions(dataset):
        return {"".join(unicodedata.normalize("NFKC", c.question).casefold().split()) for c in dataset.cases}

    def documents(dataset):
        return {str(identifier) for c in dataset.cases for identifier in c.expected_document_ids + c.attachments}

    if questions(holdout) & questions(development) or documents(holdout) & documents(development):
        raise ValueError("CHAT_E2E_HOLDOUT_INPUT_OVERLAP")


def compare_policies(*, dataset_path, output, control, candidate, settings, budget, live, verify_files=False):
    dataset = _load_dataset(dataset_path)
    for value in (control, candidate):
        if dataset.split != "HOLDOUT" or value == "legacy" or re.fullmatch(r"[0-9a-f]{64}", value):
            continue
        development = Dataset.model_validate(_record(_directory(value) / "dataset.json"))
        require_disjoint_chat_inputs(development, dataset)
    return run(dataset=dataset, output=output, control=_profile(control, settings), candidate=_profile(candidate, settings),
               budget=budget, settings=settings, live=live, verify_files=verify_files)


def improve(*, experiment, output, settings, budget, live=False, backend=None, trial=None, focus=None,
            feedback_experiment=None):
    """用封存的真实开发结果提出一版候选，并在同一开发题上真正复测。"""
    experiment = _directory(experiment)
    previous = compare(experiment)
    raw = _record(experiment / "dataset.json")
    dataset = Dataset.model_validate(raw)
    if dataset.split != "DEVELOPMENT" or previous["stage"] != "COMPLETED" or previous["recorded"] != previous["planned"]:
        raise ValueError("CHAT_E2E_COMPLETE_DEVELOPMENT_REQUIRED")
    meta = _record(experiment / "experiment.json")
    if meta["model"] != _model_identity(settings):
        raise ValueError("CHAT_E2E_MODEL_PROFILE_CHANGED")
    if focus is not None and focus not in FOCUSES:
        raise ValueError("CHAT_E2E_FOCUS_INVALID")
    baseline = meta["profiles"]["candidate"]
    prior_report = prior_meta = None
    prior_path = _directory(feedback_experiment) if feedback_experiment else None
    if prior_path is not None:
        if not focus or prior_path == experiment:
            raise ValueError("CHAT_E2E_FOCUSED_HISTORY_REQUIRED")
        prior_report = compare(prior_path)
        prior_meta = _record(prior_path / "experiment.json")
        if (prior_report["split"] != "DEVELOPMENT" or prior_report["stage"] != "COMPLETED"
            or prior_report["recorded"] != prior_report["planned"] or prior_meta["profiles"]["control"] != baseline
            or any(prior_meta[key] != meta[key] for key in ("model", "dataset_ref", "document_versions"))):
            raise ValueError("CHAT_E2E_FOCUSED_HISTORY_MISMATCH")
    output, planned = _check(dataset, output, budget, settings)
    inputs = (experiment, prior_path) if prior_path else (experiment,)
    if any(output.is_relative_to(source) or source.is_relative_to(output) for source in inputs):
        raise ValueError("CHAT_E2E_OVERLAPPING_EXPERIMENTS")
    if not live:
        return {"stage": "CHECK_PASSED", "planned": planned, "model_calls": 0,
                "evaluation_level": "CHAT_END_TO_END", "split": "DEVELOPMENT"}
    if _current_versions(dataset, settings) != meta["document_versions"]:
        raise ValueError("CHAT_E2E_DOCUMENT_VERSION_CHANGED")
    from app.modules.llm.chat_client import build_chat_llm_client
    from app.modules.agent.planner_snapshot import load_planner_snapshot

    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    write_new_json(output / "source.json", {"source_ref": digest(meta), "source_experiment": str(experiment.relative_to(TEST_ROOT)),
                                           "baseline": baseline, "authorization": budget.model_dump(),
                                           "focus": focus, "history_ref": digest(prior_meta) if prior_meta else None})
    journal = Journal(output, budget, profile_ref=digest(meta["model"]))
    feedback = {arm: values for arm, values in previous["arms"].items()}
    instruction = baseline.get("instruction")
    if baseline["kind"] == "SNAPSHOT":
        instruction = load_planner_snapshot(settings.adaptive_planner_snapshot_dir, baseline["snapshot_id"]).instruction
    payload = {"feedback": feedback, "baseline": {"kind": baseline["kind"], "instruction": instruction},
               "response_schema": Proposal.model_json_schema()}
    if focus:
        payload["focused_experiment"] = _focused_payload(focus, prior_report or previous, prior_path or experiment, dataset)
        if prior_report is not None and prior_meta is not None:
            payload["history"] = {"decision": prior_report["decision"], "arms": prior_report["arms"],
                                  "tried_instruction": prior_meta["profiles"]["candidate"].get("instruction")}
    try:
        raw_proposal = journal.call(backend or build_chat_llm_client(settings), role="ADVISOR", round_id=1,
                                   system_prompt=ADVISOR_PROMPT, user_payload=payload)
        write_new_json(output / "proposal.json", raw_proposal)
        proposal = Proposal.model_validate(raw_proposal)
    except LLMResponseError:
        result = {"stage": "FAILED", "stop_reason": "CHAT_E2E_ADVISOR_FAILED"}
    except KeyboardInterrupt:
        result = {"stage": "INTERRUPTED", "stop_reason": "USER_INTERRUPTED"}
    except (ValueError, ExperimentStopped):
        result = {"stage": "STOPPED", "stop_reason": "CHAT_E2E_PROPOSAL_REJECTED"}
    else:
        if proposal.decision == "NO_CHANGE":
            result = {"stage": "COMPLETED", "decision": "NO_CHANGE", **({"reason": proposal.reason} if proposal.reason else {})}
        else:
            candidate_text = f"{instruction}\n\n{proposal.instruction}" if focus and instruction else proposal.instruction
            remaining = budget.max_active_seconds - (journal.elapsed() + 999) // 1000
            duplicates = [text for text in [instruction, (prior_meta or {}).get("profiles", {}).get("candidate", {}).get("instruction")]
                          if text]
            if len(candidate_text) > 3000:
                result = {"stage": "STOPPED", "stop_reason": "CHAT_E2E_PROPOSAL_REJECTED"}
            elif remaining < 63 or any(text.strip() in {proposal.instruction.strip(), candidate_text.strip()} for text in duplicates):
                result = {"stage": "STOPPED", "stop_reason": "CHAT_E2E_NO_NEW_CANDIDATE_OR_BUDGET"}
            else:
                try:
                    candidate = {"kind": "EXPERIMENT", "instruction": candidate_text}
                    result = run(dataset=dataset, output=output / "retest", control=baseline, candidate=candidate,
                        settings=settings, budget=budget.model_copy(update={"max_active_seconds": remaining}), live=True, trial=trial)
                    result["retest"] = str((output / "retest").relative_to(TEST_ROOT))
                except Exception:
                    result = {"stage": "FAILED", "stop_reason": "CHAT_E2E_RETEST_SETUP_FAILED"}
    write_new_json(output / "improvement.json", {**result, "advisor_requests": journal.used, "automatically_adopted": False})
    return {**result, "advisor_requests": journal.used, "automatically_adopted": False}
