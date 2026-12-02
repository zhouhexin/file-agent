"""回放封存开发题的首轮规划故障，比较两组在只读测试库里的真实检索。"""

from collections import Counter
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.logging import offline_silent_var
from app.db.models import Document, User, WorkingCopy
from app.modules.agent import graph
from app.modules.agent.catalog import AgentCatalogService
from app.modules.agent.evolution_policy import activate_for_trial
from app.modules.agent.planner import DeterministicPlanner
from app.modules.agent.tool_registry import ToolRegistry
from app.modules.evidence_evaluation.frozen_inputs import TEST_ROOT, digest, require_test_database, write_new_json
from app.modules.evidence_harness import chat_e2e
from app.modules.evidence_harness.chat_e2e_scoring import Dataset
from app.modules.evidence_harness.optimizer import _directory
from app.modules.llm.client import LLMResponseError
from app.modules.llm.diagnostics import make_diagnostic
from app.modules.retrieval.phrase_strategy import _metadata_contains_phrase, _result_id
from app.modules.retrieval.semantic_plan import FileSearchSemanticPlan, SearchPhraseConstraint
from app.modules.retrieval.two_stage_search import TwoStageFileSearchService


def _candidate_semantic_plan(source, action):
    """从用户原条件提取连续短语，原查询里的日期和文号仍由原检索处理。"""
    if action == "TWO_SOURCE_ANCHORS":
        return graph._source_anchor_plan(source)
    if action == "TOPIC_WITHOUT_DOCUMENT_KIND":
        cleaned = graph.FileSearchQueryParser(tokenizer=None).parse(source).cleaned.strip()
        for suffix in ("通知", "文件", "报告", "办法", "材料"):
            if cleaned.endswith(suffix) and len(cleaned) - len(suffix) >= 6:
                return FileSearchSemanticPlan(core_topics=[SearchPhraseConstraint(phrase=cleaned.removesuffix(suffix))])
    return None


def _trace(source, row):
    """仅取相同运行的规划故障和检索计数，正文与原查询留在封存日志。"""
    slot = f"{row['repetition']:02d}-{row['case_id']}-{row['arm']}"
    events = []
    for path in sorted((source / "logs" / slot).glob("file-agent-*.log")):
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)
                if event.get("agent_run_id") == row["run_id"]:
                    events.append(event)
    before_search = True
    provider_error = fallback = False
    phrases = []
    for event in events:
        name = event.get("event")
        if name == "tool.invoke.started":
            before_search = False
        if before_search and name == "llm.intent.fallback":
            fallback = True
        if before_search and name == "chat.llm.codex.failed" and event.get("error_code") == "PROVIDER_ERROR":
            provider_error = True
        if name == "retrieval.phrase_strategy.phrase_completed":
            phrases.append({key: event[key] for key in ("phrase_fingerprint", "raw_result_count", "accepted_result_count")})
    return {"first_planning_provider_error": provider_error and fallback, "phrases": phrases,
            "answer_tool_executed": any(event.get("event") == "tool.invoke.started"
                                        and event.get("tool_name") == "evidence-answer" for event in events)}


def _filter_reasons(rows, phrase, require_body):
    """镜像正式短语门槛的分支，只统计结果为何被丢弃，不改变候选。"""
    counts = Counter()
    for row in rows:
        body = bool(row.get("_body_phrase_hit"))
        if require_body and not body:
            counts["REQUIRED_BODY_PHRASE_ABSENT"] += 1
        elif not body and not _metadata_contains_phrase(row, phrase):
            counts["BODY_AND_METADATA_PHRASE_ABSENT"] += 1
        elif not _result_id(row):
            counts["STABLE_RESULT_ID_MISSING"] += 1
        else:
            counts["ACCEPTED"] += 1
    return dict(counts)


def _run_arm(runtime, state, rules, expected_ids, *, action=None):
    """注入相同规划错误，只实际执行一次经过白名单和 schema 的检索。"""
    filters = []
    original = TwoStageFileSearchService.search

    def record_search(service, **kwargs):
        result = original(service, **kwargs)
        phrase = kwargs.get("exact_phrase")
        if phrase and kwargs.get("include_internal_match_flags"):
            rows = [row for row in result.get("results", []) if isinstance(row, dict)]
            counts = _filter_reasons(rows, phrase, kwargs["require_body_evidence"])
            filters.append({"phrase_fingerprint": hashlib.sha256(phrase.lower().encode("utf-8")).hexdigest()[:12],
                            "raw_result_count": len(rows), "accepted_result_count": counts.pop("ACCEPTED", 0),
                            "rejection_counts": counts,
                            "expected_file_raw_count": sum(str(row.get("document_id")) in expected_ids for row in rows)})
        return result

    failure = LLMResponseError("回放封存的首轮规划故障", diagnostic=make_diagnostic(
        category="PROVIDER_ERROR", stage="LLM_REQUEST"))
    with (
        activate_for_trial(rules) if rules is not None else nullcontext(),
        patch.object(graph, "_request_adaptive_decision", side_effect=failure) as adaptive,
        patch.object(graph, "_run_legacy_llm_planner", side_effect=failure) as legacy,
        patch.object(TwoStageFileSearchService, "search", record_search),
    ):
        state = state | graph.planning(state, runtime)
        steps = state["tool_plan"]["steps"]
        plan = {"intent": state["intent"], "first_tool": steps[0]["tool_name"] if steps else None,
                "source": state["user_intent_plan"].get("source")}
        if adaptive.call_count != 1:
            raise ValueError("FAILURE_REPLAY_FAULT_NOT_INJECTED")
        summary = {"plan": plan, "injected_legacy_errors": legacy.call_count, "phrase_checks": filters}
        if plan["first_tool"] != "hybrid-search":
            return {**summary, "outcome": "SEARCH_NOT_SELECTED"}
        if action is not None:
            # 试验只调整故障恢复中的检索参数，入口与转正文仍走原宿主规则。
            if plan["source"] != "experiment_anchored_source" or len(steps) != 1:
                return {**summary, "outcome": "RECOVERY_NOT_SELECTED"}
            tool_input = steps[0]["input"]
            semantic_plan = _candidate_semantic_plan(tool_input["query"], action)
            if semantic_plan is None:
                return {**summary, "outcome": "ACTION_NOT_AVAILABLE"}
            tool_input["semantic_plan"] = semantic_plan.model_dump(mode="json")
        state |= graph.tool_dispatch(state, runtime)
        observation = graph.observe_tool_result(state, runtime)
        item = observation["observation"]["results"][0]
        hits = set(item["document_ids"])
        body_plan = None
        if hits and observation["replan_requested"]:
            followup = graph.planning(state | observation, runtime)["tool_plan"]["steps"]
            body_plan = followup[0]["tool_name"] if followup else None
        return {**summary, "outcome": item["result_status"], "index_status": item["index_status"],
                "invocation_status": state["tool_invocations"][-1]["status"],
                "strict_hit_count": len(hits), "strict_expected_hit_count": len(hits & expected_ids),
                "next_tool": body_plan}


def _load_input(source, case_id, repetition):
    """独立核验封存开发来源并重建历史故障、文件版本和策略指纹。"""
    report = chat_e2e.compare(source)
    dataset = Dataset.model_validate(chat_e2e._record(source / "dataset.json"))
    meta = chat_e2e._record(source / "experiment.json")
    rows = {row["arm"]: row for row in report["rows"] if row["case_id"] == case_id and row["repetition"] == repetition}
    if dataset.split != "DEVELOPMENT" or rows.keys() != {"control", "candidate"} or not all(r["run_id"] for r in rows.values()):
        raise ValueError("FAILURE_REPLAY_DEVELOPMENT_PAIR_REQUIRED")
    traces = {arm: _trace(source, row) for arm, row in rows.items()}
    if not traces["candidate"]["first_planning_provider_error"]:
        raise ValueError("FAILURE_REPLAY_FIRST_PLANNING_PROVIDER_ERROR_REQUIRED")
    profiles = meta["profiles"]
    if profiles["control"]["kind"] != "SNAPSHOT" or profiles["candidate"].get("runtime_rules") is None:
        raise ValueError("FAILURE_REPLAY_FROZEN_RULE_PAIR_REQUIRED")
    case = next(case for case in dataset.cases if case.case_id == case_id)
    if case.attachments or not case.expected_document_ids:
        raise ValueError("FAILURE_REPLAY_UNATTACHED_SOURCES_REQUIRED")
    expected = {str(doc): meta["document_versions"][str(doc)] for doc in case.expected_document_ids}
    reference = {"schema_version": "chat-e2e-failure-replay-v1", "case_id": case_id, "repetition": repetition,
                 "fault": "PROVIDER_ERROR", "legacy_also_injected_if_selected": True, "model_calls": 0,
                 "source_ref": digest(chat_e2e._record(source / "integrity.json")), "input_ref": digest([case.question, expected]),
                 "profile_refs": {arm: digest(profile) for arm, profile in profiles.items()},
                 "historical": traces, "answer_quality": "NOT_EXECUTED"}
    return reference, case.question, str(dataset.user_id), expected, profiles


def _run_input(loaded, settings, *, action=None):
    """在同一只读快照跑原对照、原候选和可选的新检索参数。"""
    reference, question, user, expected, profiles = loaded
    engine = create_engine(settings.database_url, isolation_level="REPEATABLE READ", connect_args={
        "connect_timeout": 8, "options": "-c default_transaction_read_only=on -c statement_timeout=15000"})
    quiet = offline_silent_var.set(True)
    try:
        with Session(engine) as db:
            versions = db.execute(select(Document.id, WorkingCopy.current_version_id)
                .join(WorkingCopy, WorkingCopy.document_id == Document.id)
                .where(Document.id.in_(expected), Document.user_id == user, Document.ingest_status == "INDEXED",
                       WorkingCopy.status == "ACTIVE")).all()
            if {str(doc): str(version) for doc, version in versions} != expected or len(versions) != len(expected):
                raise ValueError("FAILURE_REPLAY_DOCUMENT_VERSION_CHANGED")
            if db.get(User, user) is None:
                raise ValueError("CHAT_E2E_USER_MISSING")
            registry = ToolRegistry(db=db, user_id=user)
            runtime = SimpleNamespace(context=SimpleNamespace(registry=registry, planner=DeterministicPlanner(),
                adaptive_planner_mode="enabled", catalog_snapshot=AgentCatalogService(registry=registry).build_snapshot()))
            state = {"message": question, "user_id": user, "conversation_id": str(uuid4()), "message_id": str(uuid4()),
                     "attachments": [], "planner_mode": "llm", "adaptive_planner_mode": "enabled"}
            results = {arm: _run_arm(runtime, state, profile.get("runtime_rules"), set(expected))
                       for arm, profile in profiles.items()}
            if action is not None:
                results["proposed"] = _run_arm(runtime, state, profiles["candidate"]["runtime_rules"], set(expected), action=action)
    except OperationalError as exc:
        raise ValueError("FAILURE_REPLAY_TEST_DATABASE_UNAVAILABLE") from exc
    finally:
        offline_silent_var.reset(quiet)
        engine.dispose()
    return {**reference, "replay": results}


def _replay_paths(source, output, settings):
    """保持历史实验和新输出隔离，命令只在指定测试目录运行。"""
    require_test_database(settings)
    source, output = _directory(source), _directory(output)
    if Path.cwd().resolve() != TEST_ROOT.resolve() or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError("FAILURE_REPLAY_ISOLATED_OUTPUT_REQUIRED")
    if output.exists():
        raise FileExistsError(output)
    return source, output


def replay(source, output, case_id, repetition, settings):
    """用同一数据库读快照回放一对冻结规则，仅发布脱敏阶段结果。"""
    source, output = _replay_paths(source, output, settings)
    summary = _run_input(_load_input(source, case_id, repetition), settings)
    write_new_json(output / "replay.json", summary)
    return summary
