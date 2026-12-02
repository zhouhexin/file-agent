"""保护聊天走 Codex 的入口、旧 API 兼容和安全降级。"""

import pytest

from app.core.config import Settings
from app.modules.agent.adaptive_planner import AdaptivePlannerService
from app.modules.agent.service import _build_document_summary_service, _build_receipt_summary_service
from app.modules.evidence_answer.service import EvidenceAnswerService
from app.modules.evidence_evaluation.shadow_model import (
    build_shadow_semantic_checker, shadow_capture_config, shadow_model_fields,
)
from app.modules.evidence_harness.improvement import codex_backend
from app.modules.llm.chat_client import build_chat_llm_client
from app.modules.llm.client import LLMResponseError, OpenAICompatibleLLMClient
from app.modules.llm.diagnostics import make_diagnostic
from app.modules.llm.service import LLMIntentService


@pytest.fixture
def settings():
    """Codex 模式只靠本机登录，聊天调用不需要配置 API 密钥。"""

    return Settings(database_url="postgresql://localhost/file_agent_evidence_test_unit",
        llm_enabled=True, chat_llm_provider="codex-login", chat_codex_model="fake-model",
        chat_codex_transport="https", chat_codex_proxy_url="http://localhost:7897",
        evidence_answer_enabled=True, evidence_answer_provider="llm",
        chat_document_summary_provider="llm", agent_receipt_summary_provider="llm")


@pytest.fixture
def fake_codex(monkeypatch):
    """在 CLI 边界模拟可验证的单次模型结果。"""

    calls = []

    def inspect(model, *, transport):
        assert (model, transport) == ("fake-model", "https")
        return {"model": model}

    class Transport:
        def __init__(self, spec, *, proxy_url):
            assert spec["model"] == "fake-model"
            assert proxy_url == "http://localhost:7897"

        def complete_json_with_usage(self, *, system_prompt, user_payload, max_output_tokens):
            assert max_output_tokens is None
            calls.append((system_prompt, user_payload))
            title = user_payload.get("output_schema", {}).get("title")
            if title == "PlannerDecision":
                return {"intent": "GENERAL_CHAT", "user_goal": "继续任务", "decision_type": "CLARIFY",
                        "clarification": {"question": "请问是哪项任务？"}}, {}
            if title == "UserIntentPlan":
                return {"intent": "EVIDENCE_ANSWER", "user_goal": "阅读通知"}, {}
            if "text" in user_payload.get("output_schema", {}).get("properties", {}):
                return {"text": "这是正文总结。"}, {}
            return {"answer": "正文答案"}, {}

    monkeypatch.setattr(codex_backend, "inspect", inspect)
    monkeypatch.setattr(codex_backend, "CodexLoginTransport", Transport)
    return calls


def test_chat_planners_and_text_services_use_codex(settings, fake_codex):
    """两种规划模式和用户可见总结均使用选中的聊天供应商。"""

    request = dict(message="请阅读这份通知", attachments=[], context_documents=[])
    assert LLMIntentService(settings).understand_user_request(**request).intent == "EVIDENCE_ANSWER"
    planner = AdaptivePlannerService(settings=settings)
    assert planner.decide(**request, observation=None, catalog_snapshot={}).decision_type == "CLARIFY"
    summary = _build_document_summary_service(settings=settings, db=None)
    assert summary.client.complete_text(system_prompt="总结", user_payload={}) == "这是正文总结。"
    receipt = _build_receipt_summary_service(settings=settings)
    assert receipt.summarize_receipt(verified_summary={}) == "这是正文总结。"
    assert len(fake_codex) == 4


def test_evidence_client_keeps_old_api_cache_identity(settings, fake_codex):
    """证据生成切换供应商后，不复用原 API 缓存，也不误记模型身份。"""

    service = EvidenceAnswerService.__new__(EvidenceAnswerService)
    service.settings = settings.model_copy(update={"chat_llm_provider": "openai-compatible", "llm_api_key": "fake",
        "llm_base_url": "https://example.invalid", "llm_chat_model": "fake-model"})
    assert isinstance(service._build_client(), OpenAICompatibleLLMClient)
    assert service._answer_model_name() == "fake-model"
    request = {"question": "期限是什么？", "mode": "QA", "working_copy_rows": []}
    api_key = service._request_fingerprint(**request)
    service.settings = settings
    assert service._build_client().complete_json(system_prompt="证据回答", user_payload={}) == {"answer": "正文答案"}
    assert service._answer_model_name() == "codex-login:fake-model"
    assert service._request_fingerprint(**request) != api_key


def test_codex_refuses_non_test_database_before_starting_cli(settings, monkeypatch):
    """正式数据库即使误设成 Codex，也不得启动 CLI 或外发聊天输入。"""

    monkeypatch.setattr(codex_backend, "inspect", lambda *a, **kw: pytest.fail("禁止启动 CLI"))
    client = build_chat_llm_client(settings.model_copy(update={"database_url": "postgresql://localhost/fileAgent"}))
    with pytest.raises(LLMResponseError, match="CONFIGURATION_ERROR"):
        client.complete_json(system_prompt="测试", user_payload={})


def test_codex_failure_keeps_category_and_hides_external_error(settings, monkeypatch, fake_codex):
    """CLI 失败保留额度分类，且不传出模型或程序的原始错误文本。"""

    def reject(*args, **kwargs):
        raise LLMResponseError("private-data", diagnostic=make_diagnostic(category="QUOTA_EXHAUSTED", stage="LLM_REQUEST"))

    monkeypatch.setattr(codex_backend.CodexLoginTransport, "complete_json_with_usage", reject)
    with pytest.raises(LLMResponseError, match="QUOTA_EXHAUSTED") as error:
        build_chat_llm_client(settings).complete_json(system_prompt="测试", user_payload={})
    assert "private-data" not in str(error.value)


def test_shadow_codex_is_explicit_and_records_usage(settings, monkeypatch, fake_codex):
    """Shadow 的选择独立于聊天，Codex 返回的真实用量可用于评估。"""
    calls = []

    def complete(_self, *, system_prompt, user_payload, max_output_tokens):
        calls.append(max_output_tokens)
        return {"requirements": []}, {"input_tokens": 51, "output_tokens": 13}

    monkeypatch.setattr(codex_backend.CodexLoginTransport, "complete_json_with_usage", complete)
    api = settings.model_copy(update={"llm_chat_model": "api-model", "llm_api_key": "fake",
        "llm_base_url": "https://example.invalid"})
    assert isinstance(build_shadow_semantic_checker(api).client, OpenAICompatibleLLMClient)
    codex = api.model_copy(update={"evidence_shadow_llm_provider": "codex-login"})
    client = build_shadow_semantic_checker(codex).client
    assert client.complete_json_with_usage(system_prompt="评估", user_payload={}, max_output_tokens=3000) == (
        {"requirements": []}, {"input_tokens": 51, "output_tokens": 13},
    )
    assert calls == [3000]
    assert shadow_capture_config(codex)["model"] == "fake-model"
    assert shadow_model_fields(codex)["semantic_output_limit_enforced"] is False
    assert build_shadow_semantic_checker(codex.model_copy(update={"llm_enabled": False})).client is None
