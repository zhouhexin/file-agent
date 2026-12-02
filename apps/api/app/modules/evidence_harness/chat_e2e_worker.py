"""一次真实聊天的测试子进程。输入只有真实消息和受控提示词配置。"""

import json
import os
from contextlib import nullcontext
from pathlib import Path
import signal
import sys
import time
from uuid import uuid4


def run(request):
    """复用消息服务和普通用户回执，限制测试助手可执行的工具。"""
    arm = request["profile"]
    os.environ["ADAPTIVE_PLANNER_MODE"] = "legacy" if arm["kind"] == "LEGACY" else "enabled"
    os.environ["ADAPTIVE_PLANNER_ROLLOUT_PERCENT"] = "100"
    os.environ["ADAPTIVE_PLANNER_SNAPSHOT_ID"] = arm.get("snapshot_id") or ""
    os.environ["EVIDENCE_ANSWER_CACHE_ENABLED"] = "false"
    os.environ["LOG_DIR"] = request["log_dir"]

    from sqlalchemy import select

    from app.core.config import get_settings
    from app.core.database import SessionLocal
    from app.db.models import AnswerReference, EvidenceSpan, QAAnswer, User
    from app.modules.agent.adaptive_planner import AdaptivePlannerService
    from app.modules.agent.evolution_policy import activate_for_trial
    from app.modules.agent.planner_snapshot import PROMPT_MARKER, snapshot_digest
    from app.modules.agent.service import AgentRuntimeService
    from app.modules.agent.tool_registry import ToolRegistry, UnknownToolError
    from app.modules.agent.user_receipt import build_user_task_receipt
    from app.modules.conversations.schemas import SendMessageRequest
    from app.modules.conversations.service import ConversationMessageService
    from app.modules.evidence_evaluation.frozen_inputs import TEST_ROOT, digest, require_test_database
    from app.modules.evidence_harness.chat_e2e_feedback import project_tool_failure, safe_codes

    settings = get_settings()
    require_test_database(settings)
    if Path.cwd().resolve() != TEST_ROOT.resolve() or not Path(settings.log_dir).resolve().is_relative_to(TEST_ROOT):
        raise ValueError("CHAT_E2E_TEST_CONTEXT_REQUIRED")
    blocked = []

    class ReadOnlyRegistry(ToolRegistry):
        def get(self, name):
            # 保留同一工具目录做规划，副作用工具在真实 dispatch 之前拦截并记分。
            if name not in {"hybrid-search", "evidence-answer", "intent-summary"}:
                blocked.append(name)
                raise UnknownToolError("CHAT_E2E_TOOL_BLOCKED")
            return super().get(name)

    adaptive = AdaptivePlannerService(settings=settings)
    if arm["kind"] == "EXPERIMENT":
        adaptive.system_prompt += PROMPT_MARKER + arm["instruction"]
        adaptive.snapshot_identity = {
            "snapshot_id": snapshot_digest(arm), "prompt_ref": snapshot_digest(adaptive.system_prompt),
            "provider": settings.chat_llm_provider,
            "model": settings.chat_codex_model if settings.chat_llm_provider == "codex-login" else settings.llm_chat_model,
        }
    runtime = AgentRuntimeService(
        registry_factory=lambda db, user: ReadOnlyRegistry(db=db, user_id=user),
        adaptive_planner_service=adaptive,
    )
    with SessionLocal() as db:
        user_id = request["user_id"]
        if db.scalar(select(User.id).where(User.id == user_id)) is None:
            raise ValueError("CHAT_E2E_USER_MISSING")
        params = SendMessageRequest(content=request["question"], attachments=[
            {"document_id": value} for value in request["attachments"]])
        started = time.monotonic()
        candidate = arm.get("runtime_rules")
        with activate_for_trial(candidate) if candidate is not None else nullcontext():
            execution = ConversationMessageService(db, agent_service=runtime).send_user_message(
                str(uuid4()), params, user_id=user_id,
            )
        result = execution.agent_run
        receipt = build_user_task_receipt(result, db=db).model_dump(mode="json")
        evidence = receipt.get("evidence_answer_result") or {}
        citations = []
        if receipt["response_type"] == "evidence_answer" and evidence.get("answer_id"):
            rows = db.execute(select(AnswerReference.document_id, AnswerReference.document_version_id,
                                     EvidenceSpan.page_number, EvidenceSpan.sheet_name, EvidenceSpan.cell_range,
                                     EvidenceSpan.quote)
                .select_from(AnswerReference)
                .join(EvidenceSpan, AnswerReference.evidence_span_id == EvidenceSpan.id)
                .join(QAAnswer, AnswerReference.qa_answer_id == QAAnswer.id)
                .where(QAAnswer.id == evidence["answer_id"], QAAnswer.user_id == user_id,
                       QAAnswer.conversation_id == result.conversation_id,
                       AnswerReference.document_id == EvidenceSpan.document_id,
                       AnswerReference.document_version_id == EvidenceSpan.document_version_id))
            citations = [dict(row) for row in rows.mappings()]
        events = []
        for path in Path(settings.log_dir).glob("file-agent-*.log"):
            for line in path.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                if event.get("agent_run_id") == result.agent_run_id:
                    events.append(event)
        profile_ref = digest(arm) if candidate is not None else (adaptive.snapshot_identity or {}).get("snapshot_id")
        tool_failures = []
        for tool in result.tool_invocations:
            error = tool.output_json.get("error")
            failure = project_tool_failure(
                tool.tool_name, tool.status, error.get("code") if isinstance(error, dict) else None,
            )
            if failure is not None:
                tool_failures.append(failure)
        return {"stage": "RECORDED", "duration_ms": round((time.monotonic() - started) * 1000), "receipt": receipt,
                "audit": {"run_id": result.agent_run_id, "profile_ref": profile_ref,
                    "blocked_tools": sorted(set(blocked)), "has_operation_plan": bool(result.operation_plan_id),
                    "tools": [tool.tool_name for tool in result.tool_invocations],
                    "tool_failures": tool_failures, "runtime_errors": safe_codes(result.errors),
                    "citation_sources": citations,
                    "runtime_policy_applications": sum(e.get("event") == "harness.runtime_policy.applied" for e in events),
                    "planner_fallbacks": sum(e.get("event") in {"llm.intent.fallback", "llm.intent.legacy_fallback"} for e in events)}}


def _interrupt(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _interrupt)
    try:
        print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception as exc:
        print(json.dumps({"stage": "RUN_FAILED", "error_type": type(exc).__name__}))
