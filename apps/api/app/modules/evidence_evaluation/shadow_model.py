"""在线 Shadow 选择模型，同时保留既有离线 API 评估配置。"""

import hashlib
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.modules.evidence_evaluation.frozen_inputs import digest, runtime_config
from app.modules.evidence_evaluation.semantic_checker import QUESTION_EXCERPT_PROMPT, SYSTEM_PROMPT
from app.modules.evidence_evaluation.service import build_semantic_checker
from app.modules.llm.chat_client import CodexChatClient


def shadow_model_fields(settings: Settings) -> dict:
    """日志记录实际选择的配置身份，不记录连接凭证。"""
    codex = settings.evidence_shadow_llm_provider == "codex-login"
    return {
        "semantic_model_provider": settings.evidence_shadow_llm_provider,
        "semantic_model": settings.chat_codex_model if codex else settings.llm_chat_model,
        "semantic_timeout_seconds": 60 if codex else settings.evidence_evaluation_timeout_seconds,
        "semantic_output_limit_enforced": not codex,
    }


def build_shadow_semantic_checker(
    settings: Settings, *, client: Any | None = None, requirement_report: bool = False,
):
    """显式选择 Codex 时复用独立测试库保护、登录、代理与用量记录。"""
    if client is None and settings.llm_enabled and settings.evidence_shadow_llm_provider == "codex-login":
        client = CodexChatClient(settings)
    checker = build_semantic_checker(settings, client=client)
    if requirement_report:
        checker.system_prompt += QUESTION_EXCERPT_PROMPT
    return checker


def shadow_capture_config(settings: Settings, *, requirement_report: bool = False) -> dict:
    """冻结采集按实际在线模型留档，已有离线 API 记录继续使用原格式。"""
    config = runtime_config(settings)
    if requirement_report:
        config["semantic_prompt_sha256"] = digest(SYSTEM_PROMPT + QUESTION_EXCERPT_PROMPT)
    if settings.evidence_shadow_llm_provider == "codex-login":
        from app.modules.evidence_harness.improvement import codex_backend

        root = Path(__file__).resolve().parents[1]
        files = ("evidence_evaluation/shadow_model.py", "llm/chat_client.py",
                 "evidence_harness/improvement/codex_backend.py")
        config.update(
            model=settings.chat_codex_model, service_alias="codex-login", temperature=None,
            endpoint_sha256=digest(codex_backend.ENDPOINT), timeout_seconds=60,
            transport=settings.chat_codex_transport, output_token_limit_enforced=False,
        )
        config["code_sha256"].update({name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in files})
    return config
