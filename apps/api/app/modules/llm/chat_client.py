"""按独立测试配置选择聊天模型，并复用已有 Codex CLI 隔离。"""

from typing import Any, Protocol
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.core.logging import log_event
from app.modules.llm.client import LLMResponseError, OpenAICompatibleLLMClient
from app.modules.llm.diagnostics import make_diagnostic


class ChatLLMClient(Protocol):
    """聊天规划和回答只依赖结构化 JSON 或文本输出。"""

    def complete_json(self, *, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]: ...

    def complete_text(self, *, system_prompt: str, user_payload: dict[str, Any]) -> str: ...


def build_chat_llm_client(settings: Settings) -> ChatLLMClient:
    """默认沿用原 API，只有显式选择才创建 Codex 聊天客户端。"""

    if settings.chat_llm_provider == "codex-login":
        return CodexChatClient(settings)
    return OpenAICompatibleLLMClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_chat_model,
        timeout_seconds=settings.llm_timeout_seconds,
    )


class CodexChatClient:
    """在第一次模型调用时校验本机登录，沿用聊天服务已有的失败降级。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._transport: Any = None

    def complete_json(self, *, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]:
        """以相同的业务提示和结构化输入调用 Codex。"""

        result, _ = self.complete_json_with_usage(system_prompt=system_prompt, user_payload=user_payload)
        return result

    def complete_json_with_usage(
        self, *, system_prompt: str, user_payload: dict[str, Any], max_output_tokens: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, int]]:
        """保留 CLI 实际报告的 Token 用量，供证据评估写入账本。"""

        from app.modules.evidence_harness.improvement import codex_backend

        try:
            if not (make_url(self.settings.database_url).database or "").startswith("file_agent_evidence_test"):
                raise ValueError("CHAT_CODEX_REQUIRES_TEST_DATABASE")
            if self._transport is None:
                proxy_url = self.settings.chat_codex_proxy_url
                if proxy_url:
                    proxy = urlsplit(proxy_url)
                    if (proxy.scheme not in {"http", "https"} or not proxy.hostname or not proxy.port
                        or proxy.path not in {"", "/"} or proxy.query or proxy.fragment
                        or any(char.isspace() for char in proxy_url)):
                        raise ValueError("CHAT_CODEX_PROXY_INVALID")
                spec = codex_backend.inspect(
                    self.settings.chat_codex_model, transport=self.settings.chat_codex_transport,
                )
                self._transport = codex_backend.CodexLoginTransport(spec, proxy_url=proxy_url or None)
            return self._transport.complete_json_with_usage(
                system_prompt=system_prompt, user_payload=user_payload, max_output_tokens=max_output_tokens,
            )
        except (ValueError, OSError, LLMResponseError) as exc:
            if isinstance(exc, LLMResponseError) and exc.diagnostic is not None:
                diagnostic = exc.diagnostic
            else:
                category = ("AUTHENTICATION_FAILED" if exc.args == ("CODEX_CHATGPT_LOGIN_REQUIRED",)
                            else "CONFIGURATION_ERROR")
                diagnostic = make_diagnostic(category=category, stage="LLM_REQUEST", exc=exc)
            log_event("chat.llm.codex.failed", level="WARNING", status="FAILED",
                      error_code=diagnostic.category, llm_diagnostic=diagnostic.log_fields())
            raise LLMResponseError(
                f"Codex 聊天模型调用失败（{diagnostic.category}）。", diagnostic=diagnostic,
            ) from None

    def complete_text(self, *, system_prompt: str, user_payload: dict[str, Any]) -> str:
        """将 Codex 的受控 JSON 文本字段转换回聊天总结需要的字符串。"""

        result = self.complete_json(
            system_prompt=system_prompt + '\n将最终文本放在 JSON 对象的 "text" 字段中。',
            user_payload={**user_payload, "output_schema": {
                "type": "object", "properties": {"text": {"type": "string"}},
                "required": ["text"], "additionalProperties": False,
            }},
        )
        value = result.get("text")
        if set(result) != {"text"} or not isinstance(value, str) or not value.strip():
            raise LLMResponseError("Codex 聊天文本为空或不符合输出格式。", diagnostic=make_diagnostic(
                category="RESPONSE_FORMAT_INVALID", stage="MODEL_RESPONSE_PARSE",
            ))
        return value.strip()
