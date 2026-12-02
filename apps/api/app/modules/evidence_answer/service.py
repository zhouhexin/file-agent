"""阶段五基于活动工作副本和 EvidenceSpan 的证据回答服务。

本服务负责 RAG 闭环中的检索、证据包构造、模型生成、引用校验、缓存与持久化。它不直接
访问文件系统，也不会把完整证据包写入 AgentGraphState 或普通用户回执。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import PurePosixPath
from typing import Any, Iterable

from pydantic import ValidationError
from sqlalchemy import func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import log_event
from app.db.models import (
    AgentRun,
    AnswerReference,
    Document,
    DocumentChunk,
    DocumentIndexRun,
    DocumentSummary,
    DocumentVersion,
    EvidenceSpan,
    ManagedFile,
    ManagedFileRevision,
    ManagedRoot,
    Message,
    QAAnswer,
    TrashEntry,
    UploadArchiveRecord,
    WorkingCopy,
)
from app.modules.chunks.tokenizer import ChineseLexicalTokenizer, load_default_business_terms
from app.modules.classification.summary_service import build_extractive_document_overview
from app.modules.classification.evidence_reader import (
    CurrentClassificationEvidenceReader,
)
from app.modules.file_lifecycle.shared_workspace import get_shared_workspace_id
from app.modules.file_lifecycle.trash_lookup import ExactTrashFilenameLookupService
from app.modules.llm.chat_client import ChatLLMClient, build_chat_llm_client
from app.modules.llm.client import LLMResponseError
from app.modules.llm.diagnostics import SafeErrorDiagnostic, make_diagnostic
from app.modules.retrieval.chunk_lexical_search import DocumentChunkLexicalSearchService
from app.modules.retrieval.query_parser import FileSearchQueryParser
from app.modules.retrieval.readiness import WorkingCopySearchReadinessService
from app.modules.retrieval.clarification_service import (
    FileSearchClarificationError,
    FileSearchClarificationService,
)
from app.modules.retrieval.scope_resolver import (
    ConversationFileSearchContextService,
    FileSearchScopeResolver,
)
from app.modules.retrieval.two_stage_search import TwoStageFileSearchService
from app.modules.retrieval.phrase_strategy import FileSearchPhraseStrategyService
from app.modules.evidence_answer.policy import EvidenceQuestionPolicy
from app.modules.evidence_answer.requirement_report import RequirementReport, build_requirement_report
from app.modules.evidence_answer.schemas import EvidenceItem, EvidencePackage, StructuredAnswer
from app.modules.evidence_answer.claim_support import polarity_rejection_reason
from app.modules.retrieval.explicit_sources import ExplicitSource, extract_explicit_sources


_NUMERIC_PATTERN = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?%?")
_CLAIM_STOP_TERMS = {
    "根据",
    "文件",
    "文档",
    "原文",
    "显示",
    "说明",
    "其中",
    "这个",
    "这份",
    "相关",
}
_EXPLICIT_FILENAME_SUFFIXES = {
    ".csv",
    ".doc",
    ".docx",
    ".md",
    ".pdf",
    ".txt",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".tsv",
}
_FULL_SUMMARY_CACHE_KEY = "full-document-summary-contract-v2"
_FULL_SUMMARY_MODEL_QUESTION = (
    "请基于该文件全部已提供的原文证据进行完整总结，按原文顺序覆盖标题或主题、"
    "主要事项或章节、关键要求或结论，以及附件或表格要点（如原文存在）。"
    "不要逐段照抄，不要编造原文没有的背景、关系或结论。"
)
# 普通聊天回执只需要让用户核对结论，不应把完整 EvidenceSpan 正文或内部 ID 回传。
_PUBLIC_EVIDENCE_QUOTE_MAX_CHARS = 320


class EvidenceAnswerService:
    """执行准确性优先的证据回答，并只输出普通用户可见的紧凑投影。"""

    def __init__(
        self,
        *,
        db: Session,
        user_id: str,
        conversation_id: str,
        agent_run_id: str | None = None,
        settings: Settings | None = None,
        client: Any | None = None,
        evaluation_client: Any | None = None,
    ) -> None:
        """保存请求级依赖；数据库会话和模型客户端不得写入图状态。"""

        self.db = db
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.agent_run_id = agent_run_id
        self.settings = settings or get_settings()
        self.workspace_id = get_shared_workspace_id(db)
        self.tokenizer = ChineseLexicalTokenizer(load_default_business_terms())
        self.client = client if client is not None else self._build_client()
        # 评估客户端独立注入，Shadow 不消费原回答的调用预算或改变其模型上下文。
        self.evaluation_client = evaluation_client

    def answer(
        self,
        *,
        question: str,
        document_ids: list[str] | None = None,
        answer_mode: str = "AUTO",
        response_format: str = "TEXT",
        fields: list[dict[str, Any]] | None = None,
        document_selection_clarification_id: str | None = None,
    ) -> dict[str, Any]:
        """从当前活动版本检索证据、生成回答并持久化可验证引用。

        已解决的文件选择必须携带持久化凭据。服务端验证凭据后会把所选文件范围
        视为封闭集合，后续完整文件名解析和召回都不能再次扩张到其他同名文件。
        """

        normalized_question = str(question or "").strip()
        locked_fields = _normalize_requested_fields(fields or [])
        normalized_response_format = (
            "FIELD_TABLE" if response_format == "FIELD_TABLE" and locked_fields else "TEXT"
        )
        started_at = time.perf_counter()
        requested_ids = list(
            dict.fromkeys(
                str(item) for item in (document_ids or []) if str(item)
            )
        )
        readiness = WorkingCopySearchReadinessService(
            db=self.db,
            user_id=self.user_id,
            workspace_id=self.workspace_id,
        )
        canonical_scope = readiness.canonicalize_document_ids(requested_ids)
        explicit_ids = list(canonical_scope.document_ids)
        confirmed_document_scope = False
        if document_selection_clarification_id:
            try:
                FileSearchClarificationService(
                    self.db
                ).validate_resolved_document_selection(
                    clarification_id=document_selection_clarification_id,
                    user_id=self.user_id,
                    conversation_id=self.conversation_id,
                    document_ids=requested_ids,
                )
            except FileSearchClarificationError as exc:
                return self._failure(
                    "INVALID_DOCUMENT_SELECTION",
                    f"已选择的文件范围无效：{exc}",
                )
            confirmed_document_scope = True
            log_event(
                "evidence_answer.document_selection.locked",
                settings=self.settings,
                agent_run_id=self.agent_run_id,
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                status="COMPLETED",
                event_title="锁定用户所选文件",
                stage="SCOPE",
                operator_message=(
                    f"已校验文件选择记录，本轮只允许读取用户确认的 "
                    f"{len(explicit_ids)} 份文件，不再扩张同名候选。"
                ),
                document_count=len(explicit_ids),
                clarification_id=document_selection_clarification_id,
            )
        parsed_question = FileSearchQueryParser(
            tokenizer=self.tokenizer
        ).parse(normalized_question)
        log_event(
            "evidence_answer.scope_resolved",
            settings=self.settings,
            agent_run_id=self.agent_run_id,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            status="RUNNING",
            document_count=len(explicit_ids),
            message="证据回答范围解析完成",
        )
        if not normalized_question:
            return self._failure("EMPTY_QUESTION", "请输入需要查询或总结的问题。")

        # 已确认文件选择不能再被同名回收站文件或其他全局名称结果覆盖。
        trash = (
            None
            if confirmed_document_scope
            else ExactTrashFilenameLookupService(
                db=self.db,
                user_id=self.user_id,
                workspace_id=self.workspace_id,
            ).lookup(query=normalized_question)
        )
        if trash is not None:
            self._log_completed(
                event="evidence_answer.degraded",
                started_at=started_at,
                status="NEEDS_CONFIRMATION",
                document_count=0,
                evidence_count=0,
                error_code="DOCUMENT_TRASHED",
            )
            return {
                "ok": True,
                "kind": "trash_restore_selection",
                "status": "NEEDS_CONFIRMATION",
                "message": trash["message"],
                "candidates": trash["candidates"],
                "answer": "",
                "references": [],
            }

        policy = EvidenceQuestionPolicy().decide(
            question=normalized_question,
            requested_mode=answer_mode,
        )
        mode = policy.answer_mode
        if policy.question_type == "UNSUPPORTED":
            return self._no_evidence(
                question=normalized_question,
                mode=mode,
                index_status="NO_EVIDENCE",
                message="当前回答只使用已同步文件中的证据，不能查询外部实时信息。",
            )
        exact_filename = _explicit_filename_from_question(normalized_question)
        active_rows = self._resolve_active_working_copies(explicit_ids)
        source_identities = extract_explicit_sources(normalized_question)
        if source_identities:
            if not confirmed_document_scope:
                selected, source_status = self._resolve_explicit_source_working_copies(source_identities)
                if source_status == "AMBIGUOUS":
                    return self._create_file_selection(
                        rows=selected,
                        question=normalized_question,
                        message="指定来源存在多个匹配文件，请确认每份来源对应的具体文件。",
                    )
                if source_status != "MATCHED":
                    return self._no_evidence(
                        question=normalized_question, mode=mode,
                        index_status="EXPLICIT_SOURCE_NOT_RESOLVED",
                        message="未能唯一确认全部指定来源，请在文件列表中选择这些文件后继续。",
                    )
                active_rows = selected
                explicit_ids = list(dict.fromkeys(copy.document_id for copy, _ in selected))
            # 多来源身份已解析或用户已确认，不能再按第一个扩展名缩成单文件。
            exact_filename = None
            log_event(
                "evidence_answer.explicit_sources.resolved", settings=self.settings,
                agent_run_id=self.agent_run_id, user_id=self.user_id,
                conversation_id=self.conversation_id, status="COMPLETED",
                source_count=len(source_identities), document_count=len(active_rows),
            )
        # 源侧逻辑 Document ID 不属于工作副本 Readiness 的 canonical 集合；若先
        # 使用 ``explicit_ids``，它会被当作未解析附件丢弃，进而错误回复“文件
        # 不存在”。这里只接受 Tool 绑定的稳定 ID，仍不会自行扩张到全局源目录。
        explicit_source_rows = (
            self._resolve_explicit_managed_sources(requested_ids)
            if requested_ids and not active_rows
            else []
        )
        if explicit_source_rows:
            # 由检索结果或已验证证据绑定的源侧文件应直接回答。不能先走工作副本
            # 准备检查，否则“已完成源侧分析、尚未物化”的正常首次访问会被误报为
            # 正在处理。
            return self._answer_managed_source(
                question=normalized_question,
                mode=mode,
                policy=policy,
                source_rows=explicit_source_rows,
                started_at=started_at,
                response_format=normalized_response_format,
                fields=locked_fields,
            )
        if exact_filename:
            log_event(
                "evidence_answer.exact_filename.detected",
                settings=self.settings,
                agent_run_id=self.agent_run_id,
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                status="RUNNING",
                event_title="识别完整文件名",
                stage="SCOPE",
                operator_message=(
                    "用户问题包含完整文件名，本轮将按该文件名独立确定范围，"
                    "不会依赖上一轮检索上下文。"
                ),
                filename=exact_filename,
            )
            # 用户完成同名单选后，选择范围优先于原问题中的完整文件名；否则重新
            # 全库解析会再次找出全部同名文件，形成永不结束的二次选择循环。
            # 普通会话附件仍按原规则使用完整文件名独立锁定，不能绕过歧义确认。
            exact_rows = (
                active_rows
                if confirmed_document_scope
                else self._resolve_exact_filename_working_copies(exact_filename)
            )
            source_rows = (
                []
                if confirmed_document_scope or exact_rows
                else self._resolve_exact_filename_managed_sources(exact_filename)
            )
            log_event(
                "evidence_answer.exact_filename.resolved",
                settings=self.settings,
                agent_run_id=self.agent_run_id,
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                status="COMPLETED" if exact_rows else "NOT_FOUND",
                event_title="确认目标文件",
                stage="SCOPE",
                operator_message=(
                    f"完整文件名匹配到 {len(exact_rows)} 个活动工作副本。"
                    if exact_rows
                    else f"完整文件名匹配到 {len(source_rows)} 个可读取原始文件修订。"
                ),
                recommended_action=(
                    None
                    if exact_rows
                    else "检查文件是否仍在后台导入，或确认用户提供的完整文件名。"
                ),
                filename=exact_filename,
                matched_count=len(exact_rows),
            )
            exact_selection = (
                None
                if confirmed_document_scope
                else self._exact_filename_selection(
                    exact_rows,
                    question=normalized_question,
                )
            )
            if exact_selection is not None:
                return exact_selection
            if exact_rows:
                active_rows = exact_rows
            elif len(source_rows) == 1:
                # 源侧已完成分析时直接根据已持久化正文证据回答；工作副本物化在
                # 回答记录提交后异步执行，不能把本轮降级为“正在处理”。
                return self._answer_managed_source(
                    question=normalized_question,
                    mode=mode,
                    policy=policy,
                    source_rows=source_rows,
                    started_at=started_at,
                    response_format=normalized_response_format,
                    fields=locked_fields,
                )
            elif len(source_rows) > 1:
                return self._no_evidence(
                    question=normalized_question,
                    mode=mode,
                    index_status="SOURCE_AMBIGUOUS",
                    message="找到多个同名原始文件，请补充所属目录、年份或先在检索结果中选择具体文件。",
                )
            else:
                # 未命中完整名称时，先保留“刚上传、尚未导入”的明确状态；其余场景
                # 只能展示相似文件单选，绝不能退回已推断附件或全库正文回答。
                if canonical_scope.unresolved_document_ids or (
                    explicit_ids and len(active_rows) != len(explicit_ids)
                ):
                    deleted = self._deleted_selection(requested_ids)
                    if deleted:
                        return deleted
                    prepared = readiness.prepare_on_miss(
                        query=normalized_question,
                        parsed=parsed_question,
                        unresolved_upload_document_ids=(
                            canonical_scope.unresolved_document_ids
                        ),
                    )
                    if prepared is not None:
                        return prepared
                    return self._no_evidence(
                        question=normalized_question,
                        mode=mode,
                        index_status="NO_EVIDENCE",
                        message="当前没有可用于回答的活动文件。",
                    )
                prepared = readiness.prepare_on_miss(
                    query=normalized_question,
                    parsed=parsed_question,
                    unresolved_upload_document_ids=(
                        canonical_scope.unresolved_document_ids
                    ),
                )
                if prepared is not None:
                    return prepared
                similar_selection = self._similar_filename_selection(
                    requested_filename=exact_filename,
                    question=normalized_question,
                )
                if similar_selection is not None:
                    return similar_selection
                return self._no_evidence(
                    question=normalized_question,
                    mode=mode,
                    index_status="NO_EVIDENCE",
                    message="未找到该文件。请重新附加文件，或提供更准确的完整文件名。",
                )

        if canonical_scope.unresolved_document_ids or (
            explicit_ids and len(active_rows) != len(explicit_ids)
        ):
            deleted = self._deleted_selection(requested_ids)
            if deleted:
                return deleted
            prepared = readiness.prepare_on_miss(
                query=normalized_question,
                parsed=parsed_question,
                unresolved_upload_document_ids=(
                    canonical_scope.unresolved_document_ids
                ),
            )
            if prepared is not None:
                return prepared
            return self._no_evidence(
                question=normalized_question,
                mode=mode,
                index_status="NO_EVIDENCE",
                message="当前没有可用于回答的活动文件。",
            )

        if not active_rows:
            if explicit_source_rows:
                return self._answer_managed_source(
                    question=normalized_question,
                    mode=mode,
                    policy=policy,
                    source_rows=explicit_source_rows,
                    started_at=started_at,
                    response_format=normalized_response_format,
                    fields=locked_fields,
                )
            active_rows = self._recall_active_working_copies(normalized_question)
            active_rows = self._expand_same_name_rows(active_rows)
            if active_rows:
                # 没有完整文件名或显式附件时，召回结果只能作为候选。即使只有
                # 一份候选也必须先由用户确认；多份候选允许用户选择一份或多份。
                return self._create_file_selection(
                    rows=active_rows,
                    question=normalized_question,
                    message="找到以下相似文件，请选择一份或多份后继续原任务。",
                )
            prepared = readiness.prepare_on_miss(
                query=normalized_question,
                parsed=parsed_question,
            )
            if prepared is not None:
                return prepared
        ambiguity = self._same_name_ambiguity(
            active_rows,
            explicit_ids,
            question=normalized_question,
        )
        if ambiguity is not None:
            return ambiguity
        if not active_rows:
            return self._no_evidence(
                question=normalized_question,
                mode=mode,
                index_status="NO_EVIDENCE",
                message="没有找到可用于回答的活动文件。",
            )

        use_persisted_summary = (
            policy.question_type == "SUMMARY"
            and mode != "FULL_SUMMARY"
        )
        evidence_source = "document_chunks"
        if use_persisted_summary:
            # 普通概览先复用上传或同步阶段生成的当前版本摘要。只有摘要缺失、
            # 已过期或无法回到真实 EvidenceSpan 时，才读取完整正文证据。
            items, index_status = self._load_persisted_summary_evidence(
                working_copy_rows=active_rows,
            )
            evidence_source = "document_summary"
            if not items:
                items, index_status = self._load_evidence(
                    question=normalized_question,
                    working_copy_rows=active_rows,
                    full_summary=True,
                )
                evidence_source = "document_chunks"
        else:
            items, index_status = self._load_evidence(
                question=normalized_question,
                working_copy_rows=active_rows,
                full_summary=mode == "FULL_SUMMARY",
            )
        log_event(
            "evidence_answer.retrieval_completed",
            settings=self.settings,
            agent_run_id=self.agent_run_id,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            status=index_status,
            document_count=len(active_rows),
            evidence_count=len(items),
            question_type=policy.question_type,
            evidence_source=evidence_source,
            message="阶段五回答证据检索完成",
        )
        if not items:
            if index_status in {"INDEX_PENDING", "PARTIAL_INDEX"}:
                prepared = readiness.prepare_on_miss(
                    query=normalized_question,
                    parsed=parsed_question,
                )
                if prepared is not None:
                    return prepared
                message = "相关文件暂时无法读取，请稍后重试。"
            elif index_status == "INDEX_FAILED":
                message = "相关文件的正文索引建立失败，请重新处理文件后再试。"
            else:
                message = "没有找到能够支持回答的原文证据。"
            self._log_completed(
                event="evidence_answer.degraded",
                started_at=started_at,
                status="NO_EVIDENCE",
                document_count=len(active_rows),
                evidence_count=0,
                error_code=index_status,
            )
            return self._no_evidence(
                question=normalized_question,
                mode=mode,
                index_status=index_status,
                message=message,
            )

        report_question = self._requirement_question(
            normalized_question, mode, normalized_response_format, policy.question_type,
        )
        request_fingerprint = self._request_fingerprint(
            question=normalized_question,
            mode=mode,
            working_copy_rows=active_rows,
            response_format=normalized_response_format,
            fields=locked_fields,
            report_question=report_question,
        )
        evidence_fingerprint = self._evidence_fingerprint(items)
        cached = self._read_cache(
            request_fingerprint=request_fingerprint,
            evidence_fingerprint=evidence_fingerprint,
            index_status=index_status,
        )
        if cached is not None:
            # 缺失判断基于整包证据。命中时仍需重查没有出现在最终引用中的版本。
            if cached.get("requirement_report") is not None and not self._versions_are_still_active(items):
                return self._failure("SOURCE_CHANGED", "回答生成期间文件状态发生变化，请重新查询。")
            self._log_completed(
                event="evidence_answer.cache_hit",
                started_at=started_at,
                status=str(cached.get("status") or "COMPLETED"),
                document_count=len(active_rows),
                evidence_count=len(items),
            )
            return cached

        log_event(
            "evidence_answer.package_built",
            settings=self.settings,
            agent_run_id=self.agent_run_id,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            status="COMPLETED",
            document_count=len(active_rows),
            evidence_count=len(items),
            input_chars=sum(len(item.quote) for item in items),
            message="阶段五证据包构造完成",
        )
        requirement_report = None
        try:
            package = EvidencePackage(
                # 全文总结使用规范化任务说明，避免“总结/完整总结/覆盖章节”三种
                # 同义表达让模型产生三种不同任务理解。用户原问题仍持久化到 QAAnswer。
                question=_model_question(normalized_question, mode=mode),
                question_type=policy.question_type,
                answer_mode=mode,
                response_format=normalized_response_format,
                fields=locked_fields,
                scope={
                    "mode": "explicit_documents" if explicit_ids else "conversation_then_workspace",
                    "document_ids": [version.document_id for _, version in active_rows],
                },
                evidence_items=items,
                limitations=[],
                evidence_fingerprint=evidence_fingerprint,
            )
            requirement_report = self._evaluate_shadow(
                package, question=normalized_question,
                index_status=index_status,
                report_question=report_question,
                working_copy_ids=frozenset(copy.id for copy, _ in active_rows),
            )
            structured, usage = self._generate(
                package=package,
            )
        except (LLMResponseError, ValidationError) as exc:
            # 模型或 schema 失败不能让 PostgreSQL 请求事务进入异常态，也不能返回无引用自由文本。
            log_event(
                "evidence_answer.validation_failed",
                settings=self.settings,
                level="WARNING",
                agent_run_id=self.agent_run_id,
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                status="DEGRADED",
                error_code=exc.__class__.__name__,
                message="模型响应未通过阶段五结构校验，已切换确定性降级",
            )
            structured = self._deterministic_fallback(
                items=items,
                mode=mode,
                reason="模型回答校验失败，已切换为原文抽取式摘要。",
            )
            usage = {
                "llm_calls": 0,
                "input_chars": 0,
                "fallback_error": exc.__class__.__name__,
            }
        structured, validated, validation_warnings = self._validate_or_repair_support(
            structured=structured, package=package, usage=usage,
        )
        field_table: dict[str, Any] | None = None
        field_used_ids: list[str] = []
        if normalized_response_format == "FIELD_TABLE":
            field_table, field_used_ids, field_warnings = self._validate_field_values(
                answer=structured,
                items=items,
                fields=locked_fields,
            )
            validation_warnings.extend(field_warnings)
        if validation_warnings:
            log_event(
                "evidence_answer.validation_failed",
                settings=self.settings,
                level="WARNING",
                agent_run_id=self.agent_run_id,
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                status="PARTIAL",
                rejected_claim_count=len(validation_warnings),
                message="部分模型结论未通过原文支持性校验",
            )
        has_answer = normalized_response_format == "FIELD_TABLE" or bool(validated)
        # 如果本轮只返回缺失项，也要在模型调用后重新核对来源。
        if (has_answer or requirement_report is not None) and not self._versions_are_still_active(items):
            return self._failure(
                "SOURCE_CHANGED",
                "回答生成期间文件状态发生变化，请重新查询。",
            )
        if not has_answer:
            return self._no_evidence(
                question=normalized_question,
                mode=mode,
                index_status=index_status,
                message="模型没有生成可由当前原文证据支持的结论。",
                requirement_report=requirement_report,
            )

        if field_table is not None:
            answer_text = self._render_field_table_answer(field_table)
            used_ids = field_used_ids
        else:
            answer_text, used_ids = self._render_answer(validated)
        # limitations 同样来自模型输出，不能未经校验原样进入普通聊天或检索轨迹。
        # 这里只投影后端定义的有限状态说明。
        limitations = list(validation_warnings)
        if any("文档过长" in value for value in structured.limitations):
            limitations.append("文档过长，当前回答只覆盖了已进入模型上下文的部分证据。")
        elif structured.status == "PARTIAL" or structured.limitations:
            limitations.append("当前回答只保留了通过原文校验的部分结论。")
        limitations = list(dict.fromkeys(limitations))
        status = (
            "PARTIAL"
            if limitations
            or index_status == "PARTIAL_INDEX"
            or (field_table is not None and field_table.get("missing_count", 0) > 0)
            else "COMPLETED"
        )
        record = self._persist(
            question=normalized_question,
            answer_text=answer_text,
            mode=mode,
            status=status,
            request_fingerprint=request_fingerprint,
            evidence_fingerprint=evidence_fingerprint,
            items=items,
            used_ids=used_ids,
            index_status=index_status,
            limitations=limitations,
            usage=usage,
            question_type=policy.question_type,
            field_table=field_table,
            requirement_report=requirement_report,
        )
        self._log_completed(
            event="evidence_answer.persisted",
            started_at=started_at,
            status=status,
            document_count=len(active_rows),
            evidence_count=len(items),
            qa_answer_id=record.id,
            llm_call_count=int(usage.get("llm_calls") or 0),
        )
        return self._public_payload(record=record, items=items, limitations=limitations, cached=False)

    def persist_deterministic_calculation(
        self,
        *,
        question: str,
        document_id: str,
        answer_text: str,
        calculation_result: dict[str, Any],
    ) -> str | None:
        """保存表格确定性计算结果和血缘；该路径不调用 LLM。

        计算的逐单元格依据保留在脱敏审计 JSON 中，普通聊天只展示清晰公式和文件结果。
        如果文件在执行完成前进入回收站或版本发生变化，则拒绝写入回答记录。
        """

        rows = self._resolve_active_working_copies([document_id])
        if len(rows) != 1:
            return None
        working_copy, version = rows[0]
        trace = {
            "kind": "deterministic_spreadsheet_calculation",
            "working_copy_id": working_copy.id,
            "document_version_id": version.id,
            "metric": calculation_result.get("metric") or {},
            "group_by": calculation_result.get("group_by"),
            "filters": calculation_result.get("filters") or [],
            "results": calculation_result.get("results") or [],
            "sheet_breakdown": calculation_result.get("sheet_breakdown") or [],
            "evidence_items": calculation_result.get("evidence_items") or [],
            "rows_scanned": int(calculation_result.get("rows_scanned") or 0),
            "rows_matched": int(calculation_result.get("rows_matched") or 0),
            "rows_included": int(calculation_result.get("rows_included") or 0),
            "rows_ignored": int(calculation_result.get("rows_ignored") or 0),
        }
        request_fingerprint = self._request_fingerprint(
            question=question,
            mode="TABLE_CALCULATION",
            working_copy_rows=rows,
        )
        evidence_fingerprint = hashlib.sha256(
            json.dumps(trace, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        record = QAAnswer(
            conversation_id=self.conversation_id,
            user_id=self.user_id,
            agent_run_id=self.agent_run_id,
            question=question,
            answer_text=answer_text,
            status="COMPLETED",
            answer_mode="TABLE_CALCULATION",
            request_fingerprint=request_fingerprint,
            evidence_fingerprint=evidence_fingerprint,
            prompt_version="deterministic-spreadsheet-v1",
            schema_version=self.settings.evidence_answer_schema_version,
            provider="deterministic",
            model_name="",
            usage_json={"llm_calls": 0},
            retrieval_trace_json=trace,
        )
        self.db.add(record)
        self.db.flush()
        return record.id

    def _requirement_reporting_enabled(self, mode: str, response_format: str, question_type: str) -> bool:
        """只有显式开启且进入普通原文问答时，才消费 Shadow 结果。"""
        return (
            self.settings.evidence_answer_requirement_report_enabled
            and self.settings.evidence_evaluation_mode == "shadow"
            and mode != "FULL_SUMMARY"
            and question_type != "SUMMARY"
            and response_format == "TEXT"
        )

    def _requirement_question(
        self, question: str, mode: str, response_format: str, question_type: str,
    ) -> str | None:
        """从本轮已授权消息读取原话，Planner 改写的问题不能扩张公开缺失项。"""
        if not self._requirement_reporting_enabled(mode, response_format, question_type):
            return None
        if self.agent_run_id is None:
            return question
        try:
            with self.db.begin_nested():
                return (
                    self.db.query(Message.content)
                    .join(AgentRun, AgentRun.message_id == Message.id)
                    .filter(
                        AgentRun.id == self.agent_run_id,
                        AgentRun.conversation_id == self.conversation_id,
                        AgentRun.user_id == self.user_id,
                        Message.conversation_id == self.conversation_id,
                        Message.user_id == self.user_id,
                        Message.role == "user",
                    )
                    .scalar()
                ) or None
        except SQLAlchemyError:
            # 原问题读取失败时照常回答，不能用改写后的问题代替用户原话。
            return None

    def _evaluate_shadow(
        self, package: EvidencePackage, *, question: str,
        index_status: str = "INDEX_PENDING",
        report_question: str | None = None,
        working_copy_ids: frozenset[str] = frozenset(),
        revision_ids: frozenset[str] = frozenset(),
    ) -> RequirementReport | None:
        """复用包建立后的旁观检查；仅显式开启时返回逐项审计与缺失投影。"""
        if self.settings.evidence_evaluation_mode != "shadow":
            return None
        report_enabled = self._requirement_reporting_enabled(
            package.answer_mode, package.response_format, package.question_type,
        )
        if report_question is not None:
            question = report_question
            package = package.model_copy(update={"question": report_question})
        # 开关内延迟加载，off 和缓存命中路径没有额外 SQL 或模型调用。
        try:
            from app.modules.evidence_evaluation.service import (
                EvidenceEvaluationService, log_shadow_result,
            )
            from app.modules.evidence_evaluation.shadow_model import (
                build_shadow_semantic_checker, shadow_capture_config, shadow_model_fields,
            )
            from app.modules.evidence_evaluation.version_checker import (
                AuthorizedVersionReader, VersionChecker, infer_temporal_focus,
            )

            from app.modules.evidence_evaluation.frozen_inputs import (
                FrozenCapture, RecordingSemanticClient, write_new_json,
            )
            from datetime import datetime, timezone
            from uuid import uuid4

            capture = snapshot_path = recorder = None
            def capture_failed(exc, stage):
                # 不打印异常文本、问题、路径或任何业务正文。
                try:
                    safe_code = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r"[A-Z_]+", str(exc)) else "CAPTURE_FAILED"
                    log_event("evidence_evaluation.capture", settings=self.settings,
                              agent_run_id=self.agent_run_id, status="FAILED",
                              error_code=safe_code, capture_stage=stage,
                              exception_type=type(exc).__name__ if type(exc).__name__ in {
                                  "OSError", "PermissionError", "FileNotFoundError", "FileExistsError",
                                  "ValueError", "ValidationError", "JSONDecodeError",
                              } else "Exception", message="测试快照采集失败，原评估与回答继续。")
                except Exception:
                    pass
            try:
                capture = FrozenCapture.select(self.settings, package, question)
                if capture is None and self.settings.evidence_evaluation_capture_plan:
                    log_event("evidence_evaluation.capture", settings=self.settings,
                              agent_run_id=self.agent_run_id, status="SKIPPED",
                              error_code="CAPTURE_CASE_SCOPE_NOT_MATCHED")
            except Exception as exc:
                capture_failed(exc, "CAPTURE_SETUP")
            authorized_reader = AuthorizedVersionReader(
                db=self.db, user_id=self.user_id, conversation_id=self.conversation_id,
                workspace_id=self.workspace_id, working_copy_ids=working_copy_ids,
                revision_ids=revision_ids,
            )
            focus = infer_temporal_focus(question)
            def read_versions_once(pkg):
                nonlocal snapshot_path
                snapshots = authorized_reader(pkg)
                if capture is not None:
                    try:
                        snapshot_path = capture.save_input(
                            package=pkg, versions=snapshots, original_question=question,
                            temporal_focus=focus, config=shadow_capture_config(
                                self.settings, requirement_report=report_question is not None,
                            ),
                            provenance={"agent_run_id": self.agent_run_id,
                                        "user_id": self.user_id, "conversation_id": self.conversation_id,
                                        "workspace_id": self.workspace_id,
                                        "authorized_working_copy_ids": sorted(working_copy_ids),
                                        "authorized_revision_ids": sorted(revision_ids)},
                        )
                        log_event("evidence_evaluation.capture", settings=self.settings,
                                  agent_run_id=self.agent_run_id, status="COMPLETED",
                                  case_id=capture.selection.case_id, input_sha256=snapshot_path.name)
                    except Exception as exc:
                        capture_failed(exc, "CAPTURE_INPUT_WRITE")
                return snapshots
            checker = build_shadow_semantic_checker(
                self.settings, client=self.evaluation_client, requirement_report=report_question is not None,
            )
            if capture is not None and checker.client is not None:
                recorder = RecordingSemanticClient(checker.client)
                checker.client = recorder
            evaluator = EvidenceEvaluationService(
                version_checker=VersionChecker(read_versions_once), semantic_checker=checker,
            )
            # 全文总结会规范化模型问题，版本判定必须保留用户原始的时间意图。
            result = evaluator.evaluate(package, temporal_focus=focus)
            if snapshot_path is not None:
                try:
                    write_new_json(snapshot_path / "observations" / f"{uuid4().hex}.json", {
                        "captured_at": datetime.now(timezone.utc).isoformat(),
                        "agent_run_id": self.agent_run_id, "input_sha256": snapshot_path.name,
                        "runtime_config": shadow_capture_config(
                            self.settings, requirement_report=report_question is not None,
                        ),
                        "result": result.model_dump(mode="json"),
                        "semantic_calls": recorder.calls if recorder is not None else [],
                    })
                except Exception as exc:
                    capture_failed(exc, "CAPTURE_OBSERVATION_WRITE")
            log_shadow_result(
                result, settings=self.settings, user_id=self.user_id,
                conversation_id=self.conversation_id, agent_run_id=self.agent_run_id,
                **shadow_model_fields(self.settings),
            )
            if report_question is not None:
                return build_requirement_report(result, question=report_question, index_status=index_status)
            if report_enabled:
                return RequirementReport(status="NOT_EVALUATED")
        except Exception as exc:
            # 配置、依赖、日志等失败也不能阻断原回答，不记录异常原文。
            try:
                from app.modules.llm.client import LLMConfigurationError
                from app.modules.llm.diagnostics import make_diagnostic

                diagnostic = make_diagnostic(
                    category="CONFIGURATION_ERROR" if isinstance(exc, LLMConfigurationError) else "INTERNAL_ERROR",
                    stage="SHADOW_SETUP", exc=exc,
                )
                log_event(
                    "evidence_evaluation.shadow", settings=self.settings,
                    level="WARNING", message=diagnostic.log_fields()["message"],
                    user_id=self.user_id, conversation_id=self.conversation_id,
                    agent_run_id=self.agent_run_id, status="EVALUATION_FAILED",
                    error_code="SHADOW_EVALUATION_FAILED", evaluator_version="evidence-eval-v1",
                    error_details=[diagnostic.log_fields()],
                    evidence_fingerprint=package.evidence_fingerprint,
                )
            except Exception:
                pass
            if report_enabled:
                return RequirementReport(status="EVALUATION_FAILED")
        return None

    def _build_client(self) -> ChatLLMClient | None:
        """仅在阶段五和全局 LLM 都显式启用时构造模型客户端。"""

        if (
            not self.settings.evidence_answer_enabled
            or self.settings.evidence_answer_provider != "llm"
            or not self.settings.llm_enabled
        ):
            return None
        return build_chat_llm_client(self.settings)

    def _resolve_active_working_copies(
        self, document_ids: list[str]
    ) -> list[tuple[WorkingCopy, DocumentVersion]]:
        """把上传附件或工作副本 Document ID 解析为当前活动版本。

        前端附件长期保存上传 Document ID，而后台导入会为共享工作副本创建新的
        Document。这里必须通过 UploadArchiveRecord 的受控血缘映射二者；不能仅因
        ID 不同就把已经完成导入的文件误报为仍在等待 worker。
        """

        if not document_ids:
            return []
        direct_rows = (
            self.db.query(WorkingCopy, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.id == WorkingCopy.current_version_id)
            .filter(
                WorkingCopy.workspace_id == self.workspace_id,
                WorkingCopy.status == "ACTIVE",
                WorkingCopy.document_id.in_(document_ids),
            )
            .all()
        )
        direct_by_document_id = {
            working_copy.document_id: (working_copy, version)
            for working_copy, version in direct_rows
        }
        unresolved_ids = [
            document_id
            for document_id in document_ids
            if document_id not in direct_by_document_id
        ]
        mapped_by_upload_document_id: dict[
            str,
            tuple[WorkingCopy, DocumentVersion],
        ] = {}
        if unresolved_ids:
            upload_versions = (
                self.db.query(DocumentVersion)
                .join(Document, Document.id == DocumentVersion.document_id)
                .filter(
                    DocumentVersion.document_id.in_(unresolved_ids),
                    DocumentVersion.storage_tier == "UPLOAD",
                    Document.user_id == self.user_id,
                )
                .order_by(
                    DocumentVersion.document_id.asc(),
                    DocumentVersion.version_number.desc(),
                )
                .all()
            )
            latest_upload_by_document: dict[str, DocumentVersion] = {}
            for version in upload_versions:
                latest_upload_by_document.setdefault(version.document_id, version)
            archives = (
                self.db.query(UploadArchiveRecord)
                .filter(
                    UploadArchiveRecord.upload_document_version_id.in_(
                        [version.id for version in latest_upload_by_document.values()]
                    ),
                    UploadArchiveRecord.status == "ARCHIVED",
                    UploadArchiveRecord.managed_file_id.is_not(None),
                )
                .all()
                if latest_upload_by_document
                else []
            )
            archive_by_version_id = {
                archive.upload_document_version_id: archive
                for archive in archives
            }
            managed_file_ids = {
                str(archive.managed_file_id)
                for archive in archives
                if archive.managed_file_id
            }
            mapped_rows = (
                self.db.query(WorkingCopy, DocumentVersion)
                .join(
                    DocumentVersion,
                    DocumentVersion.id == WorkingCopy.current_version_id,
                )
                .filter(
                    WorkingCopy.workspace_id == self.workspace_id,
                    WorkingCopy.status == "ACTIVE",
                    WorkingCopy.managed_file_id.in_(managed_file_ids),
                )
                .all()
                if managed_file_ids
                else []
            )
            row_by_managed_file_id = {
                working_copy.managed_file_id: (working_copy, version)
                for working_copy, version in mapped_rows
            }
            for document_id, upload_version in latest_upload_by_document.items():
                archive = archive_by_version_id.get(upload_version.id)
                if archive is None or not archive.managed_file_id:
                    continue
                row = row_by_managed_file_id.get(archive.managed_file_id)
                if row is not None:
                    mapped_by_upload_document_id[document_id] = row

        # 按用户传入顺序返回并去重；同一工作副本不能因上传 ID 和工作副本 ID 同时出现而重复回答。
        resolved: list[tuple[WorkingCopy, DocumentVersion]] = []
        seen_working_copy_ids: set[str] = set()
        for document_id in document_ids:
            row = (
                direct_by_document_id.get(document_id)
                or mapped_by_upload_document_id.get(document_id)
            )
            if row is None or row[0].id in seen_working_copy_ids:
                continue
            seen_working_copy_ids.add(row[0].id)
            resolved.append(row)
        return resolved

    def _recall_active_working_copies(
        self, question: str
    ) -> list[tuple[WorkingCopy, DocumentVersion]]:
        """通过当前活动 Chunk 索引召回候选文件，回收站不会参与检索。"""

        parsed = FileSearchQueryParser(tokenizer=self.tokenizer).parse(question)
        scope = FileSearchScopeResolver(
            session_file_service=ConversationFileSearchContextService(
                db=self.db,
                user_id=self.user_id,
            )
        ).resolve(
            query=question,
            explicit_attachment_ids=[],
            conversation_id=self.conversation_id,
        )
        search_service = TwoStageFileSearchService(
            db=self.db,
            user_id=self.user_id,
            workspace_id=self.workspace_id,
            config=self.settings,
            tokenizer=self.tokenizer,
        )
        if (
            parsed.relation_mode == "LITERAL"
            and parsed.required_topic_terms
            and parsed.supporting_topic_terms
        ):
            # 未指定文件范围时，证据回答只能从“已验证相关”文件中选择。
            # 可能相关候选仍可在检索回执中展示，但不能被提升为事实回答来源。
            result = FileSearchPhraseStrategyService(
                search_service=search_service,
                tokenizer=self.tokenizer,
            ).search_with_topic_tiers(
                original_query=question,
                parsed_query=parsed,
                scope=scope,
                exact_phrase=parsed.cleaned,
                required_topic_terms=parsed.required_topic_terms,
                supporting_topic_terms=parsed.supporting_topic_terms,
            )
        else:
            result = search_service.search(
                query=question,
                parsed_query=parsed,
                scope=scope,
            )
        version_ids = [
            str(item.get("document_version_id") or "")
            for item in result.get("results", [])
            if str(item.get("relevance_tier") or "") != "POSSIBLE"
        ][: self.settings.evidence_answer_max_documents]
        if not version_ids:
            return []
        rows = (
            self.db.query(WorkingCopy, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.id == WorkingCopy.current_version_id)
            .filter(
                WorkingCopy.workspace_id == self.workspace_id,
                WorkingCopy.status == "ACTIVE",
                WorkingCopy.current_version_id.in_(version_ids),
            )
            .all()
        )
        order = {value: index for index, value in enumerate(version_ids)}
        rows.sort(key=lambda item: order.get(item[1].id, len(order)))
        return rows

    def _resolve_explicit_source_working_copies(
        self, sources: list[ExplicitSource]
    ) -> tuple[list[tuple[WorkingCopy, DocumentVersion]], str]:
        """按共享活动副本的真实标题+正式文号校验；全部唯一才读取，拒绝部分命中。"""
        selected, ambiguous = {}, False
        for source in sources:
            rows = (
                self.db.query(WorkingCopy, DocumentVersion, Document.original_filename)
                .join(DocumentVersion, DocumentVersion.id == WorkingCopy.current_version_id)
                .join(Document, Document.id == WorkingCopy.document_id)
                .filter(
                    WorkingCopy.workspace_id == self.workspace_id,
                    WorkingCopy.status == "ACTIVE",
                    DocumentVersion.document_id == WorkingCopy.document_id,
                    or_(
                        WorkingCopy.filename.contains(source.issuer),
                        DocumentVersion.filename.contains(source.issuer),
                        Document.original_filename.contains(source.issuer),
                    ),
                )
                .limit(201)
                .all()
            )
            # 不在被截断的候选集上声称唯一，也不读取仅命中其中一份的正文。
            if len(rows) > 200:
                return [], "TOO_MANY_CANDIDATES"
            matched = [
                (copy, version) for copy, version, original in rows
                if source.matches([copy.filename, version.filename, original])
            ]
            if not matched:
                return [], "MISSING"
            ambiguous |= len(matched) > 1
            for copy, version in matched:
                selected[copy.id] = (copy, version)
        return list(selected.values()), "AMBIGUOUS" if ambiguous else "MATCHED"

    def _resolve_exact_filename_working_copies(
        self, filename: str
    ) -> list[tuple[WorkingCopy, DocumentVersion]]:
        """按完整文件名锁定共享活动副本，避免正文问答退回全库召回。"""

        identity = _normalize_filename_identity(filename)
        rows = (
            self.db.query(WorkingCopy, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.id == WorkingCopy.current_version_id)
            .filter(
                WorkingCopy.workspace_id == self.workspace_id,
                WorkingCopy.status == "ACTIVE",
                func.lower(WorkingCopy.filename) == filename.lower(),
            )
            .all()
        )
        return [
            (working_copy, version)
            for working_copy, version in rows
            if _normalize_filename_identity(working_copy.filename) == identity
        ]

    def _resolve_exact_filename_managed_sources(
        self, filename: str
    ) -> list[tuple[ManagedFileRevision, ManagedFile, ManagedRoot, DocumentVersion]]:
        """按完整文件名查找尚未被工作副本覆盖的已分析原始文件修订。"""

        identity = _normalize_filename_identity(filename)
        rows = (
            self.db.query(ManagedFileRevision, ManagedFile, ManagedRoot, DocumentVersion)
            .join(ManagedFile, ManagedFile.id == ManagedFileRevision.managed_file_id)
            .join(ManagedRoot, ManagedRoot.id == ManagedFile.root_id)
            .join(DocumentVersion, DocumentVersion.id == ManagedFileRevision.analysis_document_version_id)
            .filter(
                ManagedFileRevision.is_current.is_(True),
                ManagedFileRevision.status == "READY",
                ManagedFile.status == "ACTIVE",
                ManagedRoot.enabled.is_(True),
                func.lower(ManagedFile.filename) == filename.lower(),
            )
            .all()
        )
        result = []
        for revision, managed_file, root, version in rows:
            if _normalize_filename_identity(managed_file.filename) != identity:
                continue
            matching_copy = (
                self.db.query(WorkingCopy.id)
                .filter(
                    WorkingCopy.workspace_id == self.workspace_id,
                    WorkingCopy.managed_file_id == managed_file.id,
                    WorkingCopy.status == "ACTIVE",
                    WorkingCopy.imported_source_sha256 == revision.content_sha256,
                )
                .first()
            )
            if matching_copy is None:
                result.append((revision, managed_file, root, version))
        return result

    def _resolve_explicit_managed_sources(
        self, document_ids: list[str]
    ) -> list[tuple[ManagedFileRevision, ManagedFile, ManagedRoot, DocumentVersion]]:
        """解析由后端检索绑定的源侧逻辑 Document ID，不扩大为全局文件范围。"""

        if not document_ids:
            return []
        rows = (
            self.db.query(ManagedFileRevision, ManagedFile, ManagedRoot, DocumentVersion)
            .join(ManagedFile, ManagedFile.id == ManagedFileRevision.managed_file_id)
            .join(ManagedRoot, ManagedRoot.id == ManagedFile.root_id)
            .join(DocumentVersion, DocumentVersion.id == ManagedFileRevision.analysis_document_version_id)
            .filter(
                ManagedFileRevision.is_current.is_(True),
                ManagedFileRevision.status == "READY",
                ManagedFile.status == "ACTIVE",
                ManagedRoot.enabled.is_(True),
                ManagedFileRevision.analysis_document_id.in_(document_ids),
            )
            .all()
        )
        return rows

    def _answer_managed_source(
        self,
        *,
        question: str,
        mode: str,
        policy: Any,
        source_rows: list[tuple[ManagedFileRevision, ManagedFile, ManagedRoot, DocumentVersion]],
        started_at: float,
        response_format: str = "TEXT",
        fields: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """用当前源修订的 EvidenceSpan 回答，且不触发原始文件物理读取。"""

        items, index_status = self._load_source_evidence(
            question=question,
            source_rows=source_rows,
            full_summary=mode == "FULL_SUMMARY" or policy.question_type == "SUMMARY",
        )
        if not items:
            return self._no_evidence(
                question=question,
                mode=mode,
                index_status=index_status,
                message="该原始文件尚未获得能够支持回答的正文证据。",
            )
        evidence_fingerprint = self._evidence_fingerprint(items)
        report_question = self._requirement_question(question, mode, response_format, policy.question_type)
        request_fingerprint = self._source_request_fingerprint(
            question=question,
            mode=mode,
            source_rows=source_rows,
            response_format=response_format,
            fields=list(fields or []),
            report_question=report_question,
        )
        package = EvidencePackage(
            question=_model_question(question, mode=mode),
            question_type=policy.question_type,
            answer_mode=mode,
            response_format=response_format,
            fields=list(fields or []),
            scope={"mode": "managed_source", "revision_ids": [row[0].id for row in source_rows]},
            evidence_items=items,
            limitations=[],
            evidence_fingerprint=evidence_fingerprint,
        )
        requirement_report = self._evaluate_shadow(
            package, question=question,
            index_status=index_status,
            report_question=report_question,
            revision_ids=frozenset(row[0].id for row in source_rows),
        )
        try:
            structured, usage = self._generate(package=package)
        except (LLMResponseError, ValidationError) as exc:
            structured = self._deterministic_fallback(
                items=items, mode=mode, reason="模型回答校验失败，已切换为原文抽取式摘要。"
            )
            usage = {"llm_calls": 0, "fallback_error": exc.__class__.__name__}
        structured, validated, warnings = self._validate_or_repair_support(structured=structured, package=package, usage=usage)
        field_table: dict[str, Any] | None = None
        field_used_ids: list[str] = []
        if response_format == "FIELD_TABLE":
            field_table, field_used_ids, field_warnings = self._validate_field_values(
                answer=structured,
                items=items,
                fields=list(fields or []),
            )
            warnings.extend(field_warnings)
        has_answer = response_format == "FIELD_TABLE" or bool(validated)
        if (has_answer or requirement_report is not None) and not self._source_revisions_are_still_current(items):
            return self._failure("SOURCE_CHANGED", "回答生成期间原始文件状态发生变化，请重新查询。")
        if not has_answer:
            return self._no_evidence(
                question=question,
                mode=mode,
                index_status=index_status,
                message="模型没有生成可由当前原始文件证据支持的结论。",
                requirement_report=requirement_report,
            )
        if field_table is not None:
            answer_text = self._render_field_table_answer(field_table)
            used_ids = field_used_ids
        else:
            answer_text, used_ids = self._render_answer(validated)
        record = self._persist(
            question=question,
            answer_text=answer_text,
            mode=mode,
            status=(
                "PARTIAL"
                if warnings or (field_table is not None and field_table.get("missing_count", 0) > 0)
                else "COMPLETED"
            ),
            request_fingerprint=request_fingerprint,
            evidence_fingerprint=evidence_fingerprint,
            items=items,
            used_ids=used_ids,
            index_status=index_status,
            limitations=warnings,
            usage=usage,
            question_type=policy.question_type,
            field_table=field_table,
            requirement_report=requirement_report,
        )
        # 回答已经保存后才入队。本轮涉及的全部源修订都由同一集合物化，单个
        # 物化失败不会影响本轮已经返回的证据结论。
        from app.modules.retrieval.relevant_file_sets import RelevantFileSetService

        RelevantFileSetService(db=self.db, settings=self.settings).persist_and_enqueue(
            workspace_id=self.workspace_id,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            agent_run_id=self.agent_run_id,
            query=question,
            results=[
                {
                    "resource_type": "MANAGED_SOURCE",
                    "managed_file_id": managed_file.id,
                    "managed_file_revision_id": revision.id,
                    "relevance_tier": "RELATED",
                }
                for revision, managed_file, _root, _version in source_rows
            ],
        )
        self._log_completed(
            event="evidence_answer.managed_source.persisted",
            started_at=started_at,
            status=record.status,
            document_count=len(source_rows),
            evidence_count=len(items),
            qa_answer_id=record.id,
            llm_call_count=int(usage.get("llm_calls") or 0),
        )
        return self._public_payload(record=record, items=items, limitations=warnings, cached=False)

    def _load_source_evidence(
        self,
        *,
        question: str,
        source_rows: list[tuple[ManagedFileRevision, ManagedFile, ManagedRoot, DocumentVersion]],
        full_summary: bool,
    ) -> tuple[list[EvidenceItem], str]:
        """从源侧逻辑版本读取已索引 EvidenceSpan，不访问原始物理文件。"""

        version_to_source = {version.id: (revision, managed_file) for revision, managed_file, _root, version in source_rows}
        version_ids = list(version_to_source)
        index_ids = {
            row.document_version_id
            for row in self.db.query(DocumentIndexRun).filter(
                DocumentIndexRun.document_version_id.in_(version_ids),
                DocumentIndexRun.status == "COMPLETED",
                DocumentIndexRun.evidence_count > 0,
            ).all()
        }
        if not index_ids:
            return [], "INDEX_PENDING"
        if full_summary:
            spans = self.db.query(EvidenceSpan).filter(EvidenceSpan.document_version_id.in_(index_ids)).order_by(
                EvidenceSpan.document_version_id.asc(), EvidenceSpan.page_number.asc(), EvidenceSpan.sheet_name.asc(), EvidenceSpan.span_index.asc()
            ).limit(self.settings.evidence_answer_max_items).all()
        else:
            tokens = FileSearchQueryParser(tokenizer=self.tokenizer).parse(question).terms
            rows = (
                self.db.query(EvidenceSpan, DocumentChunk)
                .join(DocumentChunk, DocumentChunk.id == EvidenceSpan.chunk_id)
                .filter(EvidenceSpan.document_version_id.in_(index_ids))
                .order_by(DocumentChunk.chunk_index.asc(), EvidenceSpan.span_index.asc())
                .all()
            )
            spans = [
                span for span, chunk in rows
                if any(term.casefold() in f"{chunk.search_text} {chunk.text_content}".casefold() for term in tokens)
            ][: self.settings.evidence_answer_max_items]
            # “为什么被归类”“请解释这份文件”等问题的提问词未必会原样出现
            # 在正文。源侧和工作副本都必须在已有索引证据中保留受控降级，避免
            # 已完成分析的首次访问被错误回复为“没有证据”。
            if not spans:
                spans = [span for span, _chunk in rows][: self.settings.evidence_answer_max_items]
        result: list[EvidenceItem] = []
        for span in spans:
            source = version_to_source.get(span.document_version_id)
            if source is None:
                continue
            revision, managed_file = source
            result.append(EvidenceItem(
                evidence_id=span.id,
                document_id=span.document_id,
                document_version_id=span.document_version_id,
                working_copy_id=None,
                managed_file_revision_id=revision.id,
                filename=managed_file.filename,
                quote=span.quote,
                page_number=span.page_number,
                sheet_name=span.sheet_name,
                cell_range=span.cell_range,
            ))
        return result, "INDEX_READY" if len(index_ids) == len(version_ids) else "PARTIAL_INDEX"

    def _exact_filename_selection(
        self,
        rows: list[tuple[WorkingCopy, DocumentVersion]],
        *,
        question: str,
    ) -> dict[str, Any] | None:
        """多个完整同名活动副本必须先选择，不能在用户确认前合并内容。"""

        if len(rows) <= 1:
            return None
        return self._create_file_selection(
            rows=rows,
            question=question,
            message="找到多个同名文件，请选择要读取的一份或多份文件。",
        )

    def _similar_filename_selection(
        self,
        *,
        requested_filename: str,
        question: str,
    ) -> dict[str, Any] | None:
        """精确名称未命中时仅给出有限相似候选，仍需用户确认。"""

        requested = _normalize_filename_identity(requested_filename)
        requested_stem, requested_extension = _split_filename_identity(requested)
        candidates: list[tuple[float, WorkingCopy, DocumentVersion]] = []
        rows = (
            self.db.query(WorkingCopy, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.id == WorkingCopy.current_version_id)
            .filter(
                WorkingCopy.workspace_id == self.workspace_id,
                WorkingCopy.status == "ACTIVE",
            )
            .all()
        )
        for working_copy, version in rows:
            candidate = _normalize_filename_identity(working_copy.filename)
            candidate_stem, candidate_extension = _split_filename_identity(candidate)
            score = SequenceMatcher(None, requested_stem, candidate_stem).ratio()
            if requested_extension and requested_extension == candidate_extension:
                score += 0.08
            # 不以“文件”等泛词扩张候选；仅返回名称具备明显相似性的少量项目。
            if score >= 0.56:
                candidates.append((score, working_copy, version))
        candidates.sort(key=lambda item: (-item[0], item[1].filename.casefold(), item[1].id))
        selected = [(working_copy, version) for _, working_copy, version in candidates[:5]]
        if not selected:
            return None
        return self._create_file_selection(
            rows=selected,
            question=question,
            message="未找到完全同名的文件。请从相似文件中选择一份或多份；如果都不是，请重新附加文件。",
        )

    def _create_file_selection(
        self,
        *,
        rows: list[tuple[WorkingCopy, DocumentVersion]],
        question: str,
        message: str,
    ) -> dict[str, Any]:
        """持久化文件选择上下文，续跑时只能使用用户选择的 document_id。

        同名文件的文件名本身不足以帮助用户辨别来源。这里额外投影当前内容版本的
        分类建议和工作副本相对目录；它们仅用于本次选择展示，不能替代稳定 ID，也
        不能使用历史版本分类或服务器绝对路径。
        """

        metadata_by_copy_id = self._file_selection_metadata(rows=rows)

        choices = [
            {
                "option_id": f"document-{position}",
                "document_id": working_copy.document_id,
                "document_version_id": version.id,
                "working_copy_id": working_copy.id,
                "filename": working_copy.filename,
                "size_bytes": working_copy.size_bytes,
                "created_at": working_copy.created_at.isoformat(),
                "suggested_category_labels": metadata_by_copy_id.get(
                    working_copy.id, {}
                ).get("suggested_category_labels", []),
                "directory_path": metadata_by_copy_id.get(working_copy.id, {}).get(
                    "directory_path", "工作目录根目录"
                ),
            }
            for position, (working_copy, version) in enumerate(rows, start=1)
        ]
        record = FileSearchClarificationService(self.db).create(
            conversation_id=self.conversation_id,
            user_id=self.user_id,
            agent_run_id=self.agent_run_id,
            original_query=question,
            core_phrase=choices[0]["filename"],
            relation_mode="DOCUMENT_SELECTION",
            options=[
                {
                    "id": item["option_id"],
                    "label": item["filename"],
                    "description": (
                        f"大小 {item['size_bytes']} 字节，创建于 {item['created_at']}"
                    ),
                    "document_id": item["document_id"],
                    "examples": [],
                    "estimated_count": None,
                    # 选择凭据由后端保存；同时保留展示元数据，使审计记录能解释用户
                    # 当时看到的候选差异，但 resolve 仍只信任 document_id 与 option_id。
                    "suggested_category_labels": item["suggested_category_labels"],
                    "directory_path": item["directory_path"],
                }
                for item in choices
            ],
        )
        return {
            "ok": True,
            "kind": "file_selection",
            "status": "NEEDS_CLARIFICATION",
            "message": message,
            "clarification_id": record.id,
            "choices": choices,
            "answer": "",
            "references": [],
        }

    def _file_selection_metadata(
        self,
        *,
        rows: list[tuple[WorkingCopy, DocumentVersion]],
    ) -> dict[str, dict[str, Any]]:
        """读取候选当前版本分类并生成不含绝对路径的目录显示信息。"""

        document_ids = [working_copy.document_id for working_copy, _ in rows]
        classifications = CurrentClassificationEvidenceReader(
            db=self.db,
            # 候选已由共享活动工作区查询并固定；这里不能按上传者过滤，否则共享
            # 工作目录中的受管文件会错误显示为“未分类”。
            user_id=None,
            workspace_id=self.workspace_id,
        ).read(document_ids=document_ids)
        categories_by_document_version: dict[tuple[str, str], list[str]] = {}
        for classification in classifications:
            document_id = str(classification.get("document_id") or "")
            document_version_id = str(classification.get("document_version_id") or "")
            labels: list[str] = []
            for category in classification.get("categories", []):
                if not isinstance(category, dict):
                    continue
                path = [
                    str(part).strip()
                    for part in category.get("category_path", [])
                    if str(part).strip()
                ]
                label = " / ".join(path) or str(category.get("name") or "").strip()
                if label and label not in labels and len(labels) < 3:
                    labels.append(label)
            if document_id and document_version_id:
                categories_by_document_version[(document_id, document_version_id)] = (
                    labels
                )

        return {
            working_copy.id: {
                "suggested_category_labels": categories_by_document_version.get(
                    (working_copy.document_id, version.id), []
                ),
                "directory_path": self._working_copy_directory_label(working_copy),
            }
            for working_copy, version in rows
        }

    @staticmethod
    def _working_copy_directory_label(working_copy: WorkingCopy) -> str:
        """将工作副本相对路径转成用户可读目录，禁止透传服务器存储路径。"""

        normalized = (
            str(working_copy.relative_path or "").replace("\\", "/").strip("/")
        )
        if not normalized:
            return "工作目录根目录"
        parts = [
            part
            for part in PurePosixPath(normalized).parts
            if part not in {".", "..", "/"}
        ]
        if len(parts) <= 1:
            return "工作目录根目录"
        return "/".join(parts[:-1])

    def _expand_same_name_rows(
        self,
        rows: list[tuple[WorkingCopy, DocumentVersion]],
    ) -> list[tuple[WorkingCopy, DocumentVersion]]:
        """补齐召回候选的同名活动副本，避免 Top-K 恰好只返回其中一个而绕过用户选择。"""

        filenames = list({working_copy.filename for working_copy, _ in rows})
        if not filenames:
            return rows
        expanded = (
            self.db.query(WorkingCopy, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.id == WorkingCopy.current_version_id)
            .filter(
                WorkingCopy.workspace_id == self.workspace_id,
                WorkingCopy.status == "ACTIVE",
                WorkingCopy.filename.in_(filenames),
            )
            .all()
        )
        by_id = {working_copy.id: (working_copy, version) for working_copy, version in rows}
        for working_copy, version in expanded:
            by_id.setdefault(working_copy.id, (working_copy, version))
        return list(by_id.values())

    def _load_persisted_summary_evidence(
        self,
        *,
        working_copy_rows: list[tuple[WorkingCopy, DocumentVersion]],
    ) -> tuple[list[EvidenceItem], str]:
        """复用当前活动版本摘要中的原文引用，不重新读取整份正文生成逐文件摘要。"""

        version_ids = [version.id for _, version in working_copy_rows]
        summary_rows = (
            self.db.query(DocumentSummary)
            .filter(
                DocumentSummary.document_version_id.in_(version_ids),
                DocumentSummary.status == "COMPLETED",
            )
            .order_by(DocumentSummary.updated_at.desc())
            .all()
        )
        latest_by_version: dict[str, DocumentSummary] = {}
        for summary in summary_rows:
            latest_by_version.setdefault(summary.document_version_id, summary)
        if len(latest_by_version) != len(version_ids):
            return [], "SUMMARY_MISSING"

        spans = (
            self.db.query(EvidenceSpan)
            .filter(EvidenceSpan.document_version_id.in_(version_ids))
            .order_by(
                EvidenceSpan.document_version_id.asc(),
                EvidenceSpan.page_number.asc(),
                EvidenceSpan.sheet_name.asc(),
                EvidenceSpan.span_index.asc(),
            )
            .all()
        )
        spans_by_version: dict[str, list[EvidenceSpan]] = defaultdict(list)
        for span in spans:
            spans_by_version[span.document_version_id].append(span)
        row_by_version = {
            version.id: (working_copy, version)
            for working_copy, version in working_copy_rows
        }

        result: list[EvidenceItem] = []
        seen_span_ids: set[str] = set()
        for version_id in version_ids:
            summary = latest_by_version[version_id]
            quotes = _document_summary_evidence_quotes(summary)
            matched_for_version = 0
            for quote in quotes:
                span = _match_summary_quote_to_span(
                    quote=quote,
                    spans=spans_by_version.get(version_id, []),
                )
                if span is None or span.id in seen_span_ids:
                    continue
                working_copy, _version = row_by_version[version_id]
                seen_span_ids.add(span.id)
                matched_for_version += 1
                result.append(
                    EvidenceItem(
                        evidence_id=span.id,
                        document_id=span.document_id,
                        document_version_id=span.document_version_id,
                        working_copy_id=working_copy.id,
                        filename=working_copy.filename,
                        quote=span.quote,
                        page_number=span.page_number,
                        sheet_name=span.sheet_name,
                        cell_range=span.cell_range,
                    )
                )
                if matched_for_version >= 8:
                    break
            if matched_for_version == 0:
                # 摘要没有任何可验证原文引用时不能直接用于回答，统一回退正文证据。
                return [], "SUMMARY_INSUFFICIENT"
        return result, "SUMMARY_READY"

    def _load_evidence(
        self,
        *,
        question: str,
        working_copy_rows: list[tuple[WorkingCopy, DocumentVersion]],
        full_summary: bool,
    ) -> tuple[list[EvidenceItem], str]:
        """加载全量摘要证据或问题相关证据，并返回明确索引状态。"""

        version_ids = [version.id for _, version in working_copy_rows]
        index_rows = (
            self.db.query(DocumentIndexRun)
            .filter(DocumentIndexRun.document_version_id.in_(version_ids))
            .order_by(DocumentIndexRun.updated_at.desc())
            .all()
        )
        latest: dict[str, DocumentIndexRun] = {}
        for row in index_rows:
            latest.setdefault(row.document_version_id, row)
        completed = {
            version_id
            for version_id, row in latest.items()
            if row.status == "COMPLETED"
            and row.evidence_count > 0
            and row.index_version == "document-chunk-index-v2"
        }
        if not completed:
            if latest and all(row.status == "FAILED" for row in latest.values()):
                return [], "INDEX_FAILED"
            return [], "INDEX_PENDING" if latest else "NO_EVIDENCE"
        index_status = "PARTIAL_INDEX" if len(completed) != len(version_ids) else "INDEX_READY"

        if full_summary:
            spans = (
                self.db.query(EvidenceSpan)
                .join(
                    WorkingCopy,
                    (WorkingCopy.document_id == EvidenceSpan.document_id)
                    & (WorkingCopy.current_version_id == EvidenceSpan.document_version_id),
                )
                .filter(
                    EvidenceSpan.document_version_id.in_(completed),
                    WorkingCopy.workspace_id == self.workspace_id,
                    WorkingCopy.status == "ACTIVE",
                    WorkingCopy.current_version_id == EvidenceSpan.document_version_id,
                )
                .order_by(
                    EvidenceSpan.document_version_id.asc(),
                    EvidenceSpan.page_number.asc(),
                    EvidenceSpan.sheet_name.asc(),
                    EvidenceSpan.span_index.asc(),
                )
                .all()
            )
        else:
            search = DocumentChunkLexicalSearchService(
                db=self.db,
                user_id=self.user_id,
                workspace_id=self.workspace_id,
                tokenizer=self.tokenizer,
            ).search(
                query=FileSearchQueryParser(tokenizer=self.tokenizer).parse(question).cleaned,
                document_version_ids=list(completed),
                limit=self.settings.evidence_answer_max_items,
            )
            chunk_ids = [str(item.get("chunk_id") or "") for item in search]
            spans = (
                self.db.query(EvidenceSpan)
                .filter(EvidenceSpan.chunk_id.in_(chunk_ids))
                .order_by(EvidenceSpan.chunk_id.asc(), EvidenceSpan.span_index.asc())
                .all()
                if chunk_ids
                else []
            )
        row_by_version = {version.id: (working_copy, version) for working_copy, version in working_copy_rows}
        result: list[EvidenceItem] = []
        for span in spans:
            pair = row_by_version.get(span.document_version_id)
            if pair is None:
                continue
            working_copy, _ = pair
            result.append(
                EvidenceItem(
                    evidence_id=span.id,
                    document_id=span.document_id,
                    document_version_id=span.document_version_id,
                    working_copy_id=working_copy.id,
                    filename=working_copy.filename,
                    quote=span.quote,
                    page_number=span.page_number,
                    sheet_name=span.sheet_name,
                    cell_range=span.cell_range,
                )
            )
        return result, index_status

    def _generate(
        self,
        *,
        package: EvidencePackage,
    ) -> tuple[StructuredAnswer, dict[str, Any]]:
        """调用模型生成结构化结论；模型不可用时返回可验证的抽取式降级。"""

        items = package.evidence_items
        if self.client is None:
            return (
                self._deterministic_fallback(
                    items=items,
                    mode=package.answer_mode,
                    reason="当前未启用证据回答 LLM，已使用原文抽取式摘要。",
                ),
                {"llm_calls": 0, "input_chars": 0},
            )

        batches = self._evidence_batches(items)
        responses: list[StructuredAnswer] = []
        calls = 0
        input_chars = 0
        repair_calls = 0
        for batch in batches[: self.settings.evidence_answer_max_calls]:
            if calls >= self.settings.evidence_answer_max_calls:
                break
            payload = self._model_payload(package=package, items=batch)
            input_chars += sum(len(item.quote) for item in batch)
            call_started_at = time.perf_counter()
            log_event(
                "evidence_answer.llm_started",
                settings=self.settings,
                agent_run_id=self.agent_run_id,
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                status="RUNNING",
                call_index=calls + 1,
                evidence_count=len(batch),
                message="阶段五模型生成开始",
            )
            raw = self.client.complete_json(
                system_prompt=self._system_prompt(
                    answer_mode=package.answer_mode,
                    response_format=package.response_format,
                ),
                user_payload=payload,
            )
            calls += 1
            log_event(
                "evidence_answer.llm_completed",
                settings=self.settings,
                agent_run_id=self.agent_run_id,
                user_id=self.user_id,
                conversation_id=self.conversation_id,
                status="COMPLETED",
                call_index=calls,
                evidence_count=len(batch),
                duration_ms=int((time.perf_counter() - call_started_at) * 1000),
                message="阶段五模型生成完成",
            )
            parsed, repaired = self._parse_or_repair(
                raw=raw,
                payload=payload,
                repair_budget=min(
                    self.settings.evidence_answer_repair_calls - repair_calls,
                    self.settings.evidence_answer_max_calls - calls,
                ),
            )
            calls += repaired
            repair_calls += repaired
            responses.append(parsed)
        if len(responses) == 1 and len(batches) == 1:
            return responses[0], {
                "llm_calls": calls,
                "repair_calls": repair_calls,
                "input_chars": input_chars,
            }

        merged_claims = [claim.model_dump() for response in responses for claim in response.claims]
        merged_field_values = [
            field.model_dump() for response in responses for field in response.field_values
        ]
        limitations = [value for response in responses for value in response.limitations]
        if len(batches) > len(responses):
            limitations.append("文档过长，当前回答只覆盖了已进入模型上下文的部分证据。")
        return (
            StructuredAnswer(
                claims=merged_claims,
                field_values=merged_field_values,
                limitations=list(dict.fromkeys(limitations)),
                status="PARTIAL" if limitations else "COMPLETED",
            ),
            {
                "llm_calls": calls,
                "repair_calls": repair_calls,
                "input_chars": input_chars,
                "batch_count": len(responses),
            },
        )

    def _parse_or_repair(
        self, *, raw: dict[str, Any], payload: dict[str, Any], repair_budget: int
    ) -> tuple[StructuredAnswer, int]:
        """校验模型 schema，允许一次受控修复，不接受自由文本兜底。"""

        try:
            return StructuredAnswer.model_validate(raw), 0
        except ValidationError as exc:
            if (
                repair_budget < 1
                or self.client is None
            ):
                raise LLMResponseError(f"证据回答结构校验失败：{exc}") from exc
            repaired = self.client.complete_json(
                system_prompt=(
                    self._system_prompt(
                        answer_mode=str(payload.get("answer_mode") or "FOCUSED"),
                        response_format=str(payload.get("response_format") or "TEXT"),
                    )
                    + "\n上一响应未通过 schema 校验。只返回合法 JSON，不得添加新事实。"
                ),
                user_payload={**payload, "validation_error": str(exc)[:1000], "invalid_response": raw},
            )
            return StructuredAnswer.model_validate(repaired), 1

    def _evidence_batches(self, items: list[EvidenceItem]) -> list[list[EvidenceItem]]:
        """按字符上限分批，保证不会在证据中间截断文本。"""

        max_chars = self.settings.evidence_answer_max_input_chars
        batches: list[list[EvidenceItem]] = []
        current: list[EvidenceItem] = []
        current_chars = 0
        for item in items:
            size = len(item.quote)
            if current and current_chars + size > max_chars:
                batches.append(current)
                current = []
                current_chars = 0
            current.append(item)
            current_chars += size
        if current:
            batches.append(current)
        return batches or [[]]

    @staticmethod
    def _model_payload(
        *, package: EvidencePackage, items: Iterable[EvidenceItem]
    ) -> dict[str, Any]:
        """构造只含问题与已授权证据的模型输入。"""

        return {
            "question": package.question,
            "question_type": package.question_type,
            "answer_mode": package.answer_mode,
            "response_format": package.response_format,
            "fields": package.fields,
            "evidence": [
                {
                    "evidence_id": item.evidence_id,
                    "filename": item.filename,
                    "quote": item.quote,
                    "page_number": item.page_number,
                    "sheet_name": item.sheet_name,
                    "cell_range": item.cell_range,
                }
                for item in items
            ],
            "required_output": {
                "claims": (
                    []
                    if package.response_format == "FIELD_TABLE"
                    else [{"text": "结论", "evidence_ids": ["evidence-id"]}]
                ),
                "field_values": (
                    [
                        {
                            "field_key": field["key"],
                            "value": "字段原文值；未找到时为空字符串",
                            "evidence_ids": ["evidence-id"],
                            "status": "EXTRACTED 或 NOT_FOUND",
                        }
                        for field in package.fields
                    ]
                    if package.response_format == "FIELD_TABLE"
                    else []
                ),
                "limitations": [],
                "status": "COMPLETED",
            },
        }

    @staticmethod
    def _system_prompt(*, answer_mode: str, response_format: str = "TEXT") -> str:
        """返回准确性优先的阶段五提示词。"""

        base = (
            "你是文件证据回答器。只能使用 evidence 中的事实，不得使用常识补全。"
            "每条 claim 必须引用一个或多个真实 evidence_id。数字、日期、姓名必须逐字存在于引用证据；"
            "每条claim只写一个原子事实，尽量沿用原文措辞；不要在claim.text中添加题号或序号。"
            "证据不足时放入 limitations 或返回 NO_EVIDENCE。只输出符合 required_output 的 JSON 对象。"
            "历史文件中的要求和期限只证明当时规定，不能自动证明今年或当前仍然适用。"
            "用户同时询问历史要求和当前适用性时分别回答；若所选证据没有持续适用或现行依据，"
            "在 limitations 明确说明仅凭这些文件无法确认当前是否仍执行，不得推断已失效或仍有效。"
        )
        if response_format == "FIELD_TABLE":
            return (
                base
                + "当前任务只提取 fields 中由后端锁定的字段。field_key 必须逐字使用给定 key，"
                "不得合并、改名或新增字段；每个字段恰好返回一次。未找到时返回 NOT_FOUND、"
                "空 value 和空 evidence_ids。找到时 value 必须直接来自引用证据。"
            )
        if answer_mode != "FULL_SUMMARY":
            return base
        return (
            base
            + "当前任务是完整文档总结：请按原文逻辑顺序输出 3 至 8 条凝练要点，"
            "覆盖可见的主要章节或事项；不要逐句摘录、不要添加 [1] 这类引用编号。"
            "每条要点仍必须给出支持它的 evidence_id。"
        )

    def _validate_or_repair_support(
        self, *, structured: StructuredAnswer, package: EvidencePackage, usage: dict[str, Any],
    ) -> tuple[StructuredAnswer, list[dict[str, Any]], list[str]]:
        """全被拒时在既有修复/调用/输入预算内修正一次；失败仍关闭式拒答，不放宽证据校验。"""

        validated, warnings = self._validate_claims(structured, package.evidence_items, answer_mode=package.answer_mode)
        if (
            validated or package.response_format == "FIELD_TABLE" or self.client is None
            or int(usage.get("repair_calls") or 0) >= self.settings.evidence_answer_repair_calls
            or int(usage.get("llm_calls") or 0) >= self.settings.evidence_answer_max_calls
            or sum(len(item.quote) for item in package.evidence_items) > self.settings.evidence_answer_max_input_chars
        ):
            return structured, validated, warnings
        # 结构修复与支持性修复共用一个预算，不能为了回答成功无限追加模型调用。
        usage["llm_calls"] = int(usage.get("llm_calls") or 0) + 1
        usage["repair_calls"] = int(usage.get("repair_calls") or 0) + 1
        usage["support_repair_calls"] = 1
        started = time.perf_counter()
        try:
            raw = self.client.complete_json(
                system_prompt=self._system_prompt(answer_mode=package.answer_mode, response_format=package.response_format)
                + "上一轮所有结论都未通过原文支持性校验。只修正回答：逐条沿用原文表述，每条只写一个事实；"
                "保留原文数字、日期与否定关系，使用本次真实evidence_id，不加序号。无法支持的要求放入limitations。",
                user_payload={
                    **self._model_payload(package=package, items=package.evidence_items),
                    "support_validation": {"error_code": "ALL_CLAIMS_REJECTED", "repair_attempt": 1, "max_repairs": 1},
                },
            )
            repaired = StructuredAnswer.model_validate(raw)
            validated, warnings = self._validate_claims(repaired, package.evidence_items, answer_mode=package.answer_mode)
            log_event(
                "evidence_answer.support_repair", settings=self.settings, agent_run_id=self.agent_run_id,
                user_id=self.user_id, conversation_id=self.conversation_id,
                status="COMPLETED" if validated else "FAILED", duration_ms=int((time.perf_counter() - started) * 1000),
                accepted_claim_count=len(validated), message="回答原文支持性修正完成。",
            )
            return repaired, validated, warnings
        except (LLMResponseError, ValidationError) as exc:
            diagnostic = getattr(exc, "diagnostic", None)
            if not isinstance(diagnostic, SafeErrorDiagnostic):
                diagnostic = make_diagnostic(
                    category="SCHEMA_INVALID" if isinstance(exc, ValidationError) else "UNKNOWN_LLM_ERROR",
                    stage="ANSWER_SUPPORT_REPAIR", exc=exc,
                )
            log_event(
                "evidence_answer.support_repair", settings=self.settings, agent_run_id=self.agent_run_id,
                user_id=self.user_id, conversation_id=self.conversation_id, level="WARNING", status="FAILED",
                duration_ms=int((time.perf_counter() - started) * 1000), error_code=type(exc).__name__,
                error_details=[diagnostic.log_fields()],
                message="回答原文支持性修正失败，未返回未经验证的结论。",
            )
            return structured, validated, warnings

    def _validate_claims(
        self,
        answer: StructuredAnswer,
        items: list[EvidenceItem],
        *,
        answer_mode: str,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """验证引用存在且关键数字受到引用文本支持。"""

        item_map = {item.evidence_id: item for item in items}
        valid: list[dict[str, Any]] = []
        warnings: list[str] = []
        rejection_counts: dict[str, int] = {}

        def reject(code: str) -> None:
            """只保存固定原因码和计数，不记录被拒结论或原文；用户只看到有限状态说明。"""

            rejection_counts[code] = rejection_counts.get(code, 0) + 1
            warnings.append("当前回答仅保留了通过原文校验的结论，未通过的内容没有展示。")

        for claim in answer.claims:
            evidence_ids = list(dict.fromkeys(claim.evidence_ids))
            cited = [item_map[value] for value in evidence_ids if value in item_map]
            if not cited:
                reject("CLAIM_REFERENCE_INVALID")
                continue
            evidence_text = "\n".join(item.quote for item in cited)
            claim_numbers = {_normalize_number(value) for value in _NUMERIC_PATTERN.findall(claim.text)}
            evidence_numbers = {_normalize_number(value) for value in _NUMERIC_PATTERN.findall(evidence_text)}
            if claim_numbers - evidence_numbers:
                reject("CLAIM_NUMBER_UNSUPPORTED")
                continue
            claim_terms = {
                value
                for value in self.tokenizer.tokenize(claim.text)
                if len(value) >= 2
                and not value.isdigit()
                and value not in _CLAIM_STOP_TERMS
            }
            evidence_terms = {
                value
                for value in self.tokenizer.tokenize(evidence_text)
                if len(value) >= 2 and not value.isdigit()
            }
            overlap_ratio = (
                len(claim_terms.intersection(evidence_terms)) / len(claim_terms)
                if claim_terms
                else 1.0
            )
            # 全文总结允许在不改变数字、否定关系和引用边界的前提下压缩表述；
            # 仍要求至少一半关键事实词可回到原文，避免把自然语言概括误判为幻觉。
            if answer_mode == "FULL_SUMMARY":
                required_overlap = 0.6 if len(claim_terms) <= 6 else 0.5
            else:
                required_overlap = 0.8 if len(claim_terms) <= 6 else 0.65
            if overlap_ratio < required_overlap:
                reject("CLAIM_TERM_OVERLAP_INSUFFICIENT")
                continue
            rejection = polarity_rejection_reason(
                claim=claim.text, quotes=[item.quote for item in cited], tokenizer=self.tokenizer,
                stop_terms=_CLAIM_STOP_TERMS, required_overlap=required_overlap,
            )
            if rejection:
                reject(rejection)
                continue
            valid.append({"text": claim.text.strip(), "evidence_ids": [item.evidence_id for item in cited]})
        log_event(
            "evidence_answer.claims_validated", settings=self.settings, agent_run_id=self.agent_run_id,
            user_id=self.user_id, conversation_id=self.conversation_id,
            level="WARNING" if rejection_counts else "INFO", status="PARTIAL" if rejection_counts else "COMPLETED",
            claim_count=len(answer.claims), accepted_claim_count=len(valid),
            rejected_claim_count=sum(rejection_counts.values()), rejection_reason_counts=rejection_counts,
            message="模型结论原文支持性校验完成。",
        )
        return valid, warnings

    def _validate_field_values(
        self,
        *,
        answer: StructuredAnswer,
        items: list[EvidenceItem],
        fields: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], list[str], list[str]]:
        """按后端锁定 schema 校验字段值，不接受模型合并或新增字段。"""

        item_map = {item.evidence_id: item for item in items}
        candidates = {}
        for candidate in answer.field_values:
            candidates.setdefault(candidate.field_key, candidate)
        result_fields: list[dict[str, Any]] = []
        used_ids: list[str] = []
        missing_count = 0
        for field in fields:
            key = str(field["key"])
            candidate = candidates.get(key)
            cited = [
                item_map[evidence_id]
                for evidence_id in list(dict.fromkeys(candidate.evidence_ids if candidate else []))
                if evidence_id in item_map
            ]
            value = " ".join(str(candidate.value if candidate else "").split()).strip()
            supported = bool(
                candidate
                and candidate.status == "EXTRACTED"
                and value
                and cited
                and _field_value_is_supported(value=value, evidence_items=cited)
            )
            if not supported:
                missing_count += 1
                result_fields.append(
                    {
                        "key": key,
                        "label": str(field["label"]),
                        "field_type": str(field.get("field_type") or "string"),
                        "value": None,
                        "status": "MISSING",
                        "page_number": None,
                    }
                )
                continue
            cited_ids = [item.evidence_id for item in cited]
            for evidence_id in cited_ids:
                if evidence_id not in used_ids:
                    used_ids.append(evidence_id)
            result_fields.append(
                {
                    "key": key,
                    "label": str(field["label"]),
                    "field_type": str(field.get("field_type") or "string"),
                    "value": value,
                    "status": "EXTRACTED",
                    "page_number": cited[0].page_number,
                }
            )
        return (
            {
                "presentation": "TABLE",
                "record_count": 1,
                "fields": result_fields,
                "missing_count": missing_count,
                "original_unchanged": True,
            },
            used_ids,
            [],
        )

    @staticmethod
    def _render_field_table_answer(field_table: dict[str, Any]) -> str:
        """生成不承载字段事实的简短文本回执，具体值由结构化字段表展示。"""

        total = len(list(field_table.get("fields") or []))
        missing = int(field_table.get("missing_count") or 0)
        if missing:
            return f"已识别 {total - missing} 个字段，{missing} 个字段未取得足够证据。"
        return f"已识别 {total} 个字段，结果已按表格展示。"

    @staticmethod
    def _deterministic_fallback(
        *,
        items: list[EvidenceItem],
        mode: str,
        reason: str,
    ) -> StructuredAnswer:
        """在模型不可用时仍为全文总结返回稳定、可审计的抽取式概览。"""

        usable = [item for item in items if item.quote.strip()]
        if mode == "FULL_SUMMARY":
            overview = build_extractive_document_overview(
                filename=usable[0].filename if usable else "文件",
                full_text="\n".join(item.quote for item in usable),
            )
            if overview:
                # 概览仅由当前证据原句抽取而来，因此保留全部参与证据的审计边界。
                return StructuredAnswer(
                    claims=[
                        {
                            "text": overview,
                            "evidence_ids": [item.evidence_id for item in usable],
                        }
                    ],
                    limitations=[reason],
                    status="PARTIAL",
                )
        return StructuredAnswer(
            claims=[
                {"text": item.quote.strip(), "evidence_ids": [item.evidence_id]}
                for item in usable[: min(8, len(usable))]
            ],
            limitations=[reason],
            status="PARTIAL",
        )

    @staticmethod
    def _render_answer(claims: list[dict[str, Any]]) -> tuple[str, list[str]]:
        """保存稳定引用顺序，但不把内部编号拼入普通用户回答。"""

        ordered_ids: list[str] = []
        parts: list[str] = []
        for claim in claims:
            for evidence_id in claim["evidence_ids"]:
                if evidence_id not in ordered_ids:
                    ordered_ids.append(evidence_id)
            # AnswerReference 持久化审计引用；界面仅展示自然语言结论和文件卡。
            parts.append(str(claim["text"]))
        return "\n\n".join(parts), ordered_ids

    def _persist(
        self,
        *,
        question: str,
        answer_text: str,
        mode: str,
        status: str,
        request_fingerprint: str,
        evidence_fingerprint: str,
        items: list[EvidenceItem],
        used_ids: list[str],
        index_status: str,
        limitations: list[str],
        usage: dict[str, Any],
        question_type: str,
        field_table: dict[str, Any] | None = None,
        requirement_report: RequirementReport | None = None,
    ) -> QAAnswer:
        """保存回答与稳定 EvidenceSpan 引用，不保存普通 UI 不需要的重复正文。"""

        record = QAAnswer(
            conversation_id=self.conversation_id,
            user_id=self.user_id,
            agent_run_id=self.agent_run_id,
            question=question,
            answer_text=answer_text,
            status=status,
            answer_mode=mode,
            request_fingerprint=request_fingerprint,
            evidence_fingerprint=evidence_fingerprint,
            prompt_version=self.settings.evidence_answer_prompt_version,
            schema_version=self.settings.evidence_answer_schema_version,
            provider=self.settings.evidence_answer_provider,
            model_name=self._answer_model_name(),
            usage_json=usage,
            retrieval_trace_json={
                "index_status": index_status,
                "evidence_count": len(items),
                "limitations": limitations,
                "question_type": question_type,
                **({"field_table": field_table} if field_table is not None else {}),
                **self._requirement_report_payload(requirement_report),
            },
        )
        self.db.add(record)
        self.db.flush()
        item_map = {item.evidence_id: item for item in items}
        for reference_index, evidence_id in enumerate(used_ids, start=1):
            item = item_map[evidence_id]
            self.db.add(
                AnswerReference(
                    qa_answer_id=record.id,
                    evidence_span_id=item.evidence_id,
                    document_id=item.document_id,
                    document_version_id=item.document_version_id,
                    # 源侧证据没有工作副本；nullable 外键用于保留同一套引用审计，
                    # 不能由此推导文件可操作性。
                    working_copy_id=item.working_copy_id,
                    reference_index=reference_index,
                    label=item.filename,
                )
            )
        self.db.flush()
        return record

    def _read_cache(
        self, *, request_fingerprint: str, evidence_fingerprint: str, index_status: str,
    ) -> dict[str, Any] | None:
        """只复用证据指纹完全相同且引用仍属于活动当前版本的回答。"""

        if not self.settings.evidence_answer_cache_enabled:
            return None
        record = (
            self.db.query(QAAnswer)
            .filter(
                QAAnswer.user_id == self.user_id,
                QAAnswer.conversation_id == self.conversation_id,
                QAAnswer.request_fingerprint == request_fingerprint,
                QAAnswer.evidence_fingerprint == evidence_fingerprint,
                QAAnswer.prompt_version == self.settings.evidence_answer_prompt_version,
                QAAnswer.schema_version == self.settings.evidence_answer_schema_version,
                QAAnswer.status.in_(["COMPLETED", "PARTIAL"]),
            )
            .order_by(QAAnswer.created_at.desc())
            .first()
        )
        if record is None:
            return None
        trace = record.retrieval_trace_json or {}
        report = trace.get("requirement_report")
        # 索引覆盖变化或上次未能评估时，旧缺失清单不能代表这次证据。
        if report is not None and (
            trace.get("index_status") != index_status
            or report.get("status") in {"NOT_EVALUATED", "EVALUATION_FAILED"}
        ):
            return None
        refs = (
            self.db.query(AnswerReference, WorkingCopy, EvidenceSpan)
            .outerjoin(WorkingCopy, WorkingCopy.id == AnswerReference.working_copy_id)
            .join(EvidenceSpan, EvidenceSpan.id == AnswerReference.evidence_span_id)
            .filter(
                AnswerReference.qa_answer_id == record.id,
                # 工作副本引用必须仍是当前活动版本；源侧引用改由下方修订校验。
                (AnswerReference.working_copy_id.is_(None))
                | ((WorkingCopy.status == "ACTIVE") & (WorkingCopy.current_version_id == AnswerReference.document_version_id)),
            )
            .order_by(AnswerReference.reference_index.asc())
            .all()
        )
        expected = self.db.query(AnswerReference).filter(AnswerReference.qa_answer_id == record.id).count()
        if not refs or len(refs) != expected:
            return None
        items = [
            EvidenceItem(
                evidence_id=span.id,
                document_id=reference.document_id,
                document_version_id=reference.document_version_id,
                working_copy_id=working_copy.id if working_copy is not None else None,
                managed_file_revision_id=self._source_revision_id_for_version(reference.document_version_id),
                filename=working_copy.filename if working_copy is not None else reference.label,
                quote=span.quote,
                page_number=span.page_number,
                sheet_name=span.sheet_name,
                cell_range=span.cell_range,
            )
            for reference, working_copy, span in refs
        ]
        if any(item.working_copy_id is None for item in items):
            if not self._source_revisions_are_still_current(items):
                return None
        limitations = list(trace.get("limitations") or [])
        return self._public_payload(record=record, items=items, limitations=limitations, cached=True)

    def _public_payload(
        self,
        *,
        record: QAAnswer,
        items: list[EvidenceItem],
        limitations: list[str],
        cached: bool,
    ) -> dict[str, Any]:
        """生成普通回执投影，只返回最终结论实际引用的受限原文依据。

        数据库中的 ``AnswerReference`` 是完整审计事实；普通用户只需要查看可核对的
        原文片段和页码、工作表或单元格定位。因此这里不能把本轮所有召回证据、内部
        evidence ID、Chunk ID 或检索轨迹直接输出，也不能把未被最终结论使用的召回
        内容误展示为回答依据。
        """

        cards: dict[str, dict[str, Any]] = {}
        items_by_evidence_id = {item.evidence_id: item for item in items}
        answer_references = (
            self.db.query(AnswerReference)
            .filter(AnswerReference.qa_answer_id == record.id)
            .order_by(AnswerReference.reference_index.asc())
            .all()
        )
        # 只有可追溯到已持久化 AnswerReference 的原文，才进入普通用户回执。
        referenced_items = [
            item
            for reference in answer_references
            if (item := items_by_evidence_id.get(reference.evidence_span_id)) is not None
            and item.document_id == reference.document_id
        ]
        document_ids = list(dict.fromkeys(item.document_id for item in referenced_items))
        category_labels: dict[str, list[str]] = defaultdict(list)
        current_classifications = CurrentClassificationEvidenceReader(
            db=self.db,
            # document_ids 已来自本服务完成授权的当前回答证据范围。
            user_id=None,
            workspace_id=self.workspace_id,
        ).read(document_ids=document_ids)
        for document in current_classifications:
            for category in document.get("categories", []):
                path = [
                    str(value)
                    for value in (category.get("category_path") or [])
                    if str(value)
                ]
                label = " / ".join(path) or str(category.get("name") or "")
                document_id = str(document.get("document_id") or "")
                if (
                    label
                    and label not in category_labels[document_id]
                    and len(category_labels[document_id]) < 3
                ):
                    category_labels[document_id].append(label)
        reference_indexes_by_document: dict[str, list[int]] = defaultdict(list)
        for reference in answer_references:
            item = items_by_evidence_id.get(reference.evidence_span_id)
            if item is None or item.document_id != reference.document_id:
                # 正常情况下不会发生；出现时宁可隐藏无法与当前活动证据对应的内容，
                # 也不能把旧版本或未授权原文作为本轮证据展示。
                continue
            reference_indexes_by_document[item.document_id].append(reference.reference_index)
            card = cards.setdefault(
                item.document_id,
                {
                    "document_id": item.document_id,
                    "document_version_id": item.document_version_id,
                    "working_copy_id": item.working_copy_id,
                    "filename": item.filename,
                    "category_labels": category_labels.get(item.document_id, []),
                    "availability": "AVAILABLE" if item.working_copy_id else "SOURCE_ANALYZED",
                    "availability_message": "文件可用" if item.working_copy_id else "已从受管原始文件读取，工作副本正在后台生成",
                    "can_open": bool(item.working_copy_id),
                    "can_restore": False,
                    "reference_indexes": [],
                    "evidence_items": [],
                },
            )
            card["reference_indexes"].append(reference.reference_index)
            # 只投影受限文本与可读定位；不把 evidence ID、Chunk ID 或文件系统路径交给前端。
            card["evidence_items"].append(
                {
                    "quote": _public_evidence_quote(item.quote),
                    "page_number": item.page_number,
                    "sheet_name": item.sheet_name,
                    "cell_range": item.cell_range,
                }
            )
        return {
            "ok": True,
            "kind": "evidence_answer",
            "status": record.status,
            "answer_id": record.id,
            # 兼容旧 QAAnswer 已保存的 [1] 引用后缀；引用事实仍由 AnswerReference 保留。
            "answer": _strip_legacy_inline_reference_indexes(
                record.answer_text,
                reference_indexes={
                    index
                    for indexes in reference_indexes_by_document.values()
                    for index in indexes
                },
            ),
            "limitations": limitations,
            "references": list(cards.values()),
            "field_table": (record.retrieval_trace_json or {}).get("field_table"),
            **({
                "requirement_report": record.retrieval_trace_json["requirement_report"]
            } if (record.retrieval_trace_json or {}).get("requirement_report") is not None else {}),
            "cached": cached,
        }

    @staticmethod
    def _requirement_report_payload(report: RequirementReport | None) -> dict[str, Any]:
        """审计沿 Tool 输出和回答轨迹保存，由用户回执另行做安全投影。"""
        return {"requirement_report": report.model_dump(mode="json")} if report is not None else {}

    def _answer_model_name(self) -> str:
        """记录实际配置的聊天模型，并隔离 API 与 Codex 的回答缓存。"""

        if self.settings.chat_llm_provider == "codex-login":
            return f"codex-login:{self.settings.chat_codex_model}"
        return self.settings.llm_chat_model

    def _request_fingerprint(
        self,
        *,
        question: str,
        mode: str,
        working_copy_rows: list[tuple[WorkingCopy, DocumentVersion]],
        response_format: str = "TEXT",
        fields: list[dict[str, Any]] | None = None,
        report_question: str | None = None,
    ) -> str:
        """计算包含问题、回答模式和当前内容版本的请求指纹。"""

        payload = {
            # 等价的全文总结用同一个指纹，确保先生成的经校验结果能被后续同义问法复用。
            "question": (
                _FULL_SUMMARY_CACHE_KEY
                if mode == "FULL_SUMMARY"
                else " ".join(question.split()).casefold()
            ),
            "mode": mode,
            "response_format": response_format,
            "fields": [
                (field.get("key"), field.get("label"), field.get("field_type"))
                for field in list(fields or [])
            ],
            "versions": sorted(
                (working_copy.id, version.id, version.sha256)
                for working_copy, version in working_copy_rows
            ),
            "prompt": self.settings.evidence_answer_prompt_version,
            "schema": self.settings.evidence_answer_schema_version,
            "model": self._answer_model_name(),
        }
        if report_question is not None:
            # 关闭报告的既有缓存不包含逐项判断，不能用来跳过本次评估。
            payload["requirement_report"] = ["question-excerpt-v1", report_question]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def _source_request_fingerprint(
        self,
        *,
        question: str,
        mode: str,
        source_rows: list[tuple[ManagedFileRevision, ManagedFile, ManagedRoot, DocumentVersion]],
        response_format: str = "TEXT",
        fields: list[dict[str, Any]] | None = None,
        report_question: str | None = None,
    ) -> str:
        """为源侧证据回答构造仅依赖当前修订的缓存失效指纹。"""

        payload = {
            "question": _FULL_SUMMARY_CACHE_KEY if mode == "FULL_SUMMARY" else " ".join(question.split()).casefold(),
            "mode": mode,
            "response_format": response_format,
            "fields": [
                (field.get("key"), field.get("label"), field.get("field_type"))
                for field in list(fields or [])
            ],
            "revisions": sorted((revision.id, revision.content_sha256, version.id) for revision, _file, _root, version in source_rows),
            "prompt": self.settings.evidence_answer_prompt_version,
            "schema": self.settings.evidence_answer_schema_version,
            "model": self._answer_model_name(),
        }
        if report_question is not None:
            payload["requirement_report"] = ["question-excerpt-v1", report_question]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    @staticmethod
    def _evidence_fingerprint(items: list[EvidenceItem]) -> str:
        """根据证据 ID、版本和正文摘要生成可失效指纹。"""

        payload = [
            (item.evidence_id, item.document_version_id, hashlib.sha256(item.quote.encode("utf-8")).hexdigest())
            for item in items
        ]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()

    def _versions_are_still_active(self, items: list[EvidenceItem]) -> bool:
        """在写入回答前重新检查所有引用的工作副本状态和当前版本。"""

        expected = {(item.working_copy_id, item.document_version_id) for item in items}
        rows = (
            self.db.query(WorkingCopy.id, WorkingCopy.current_version_id)
            .filter(
                WorkingCopy.id.in_([value[0] for value in expected]),
                WorkingCopy.status == "ACTIVE",
            )
            .all()
        )
        return {(row.id, row.current_version_id) for row in rows} == expected

    def _source_revisions_are_still_current(self, items: list[EvidenceItem]) -> bool:
        """提交源侧回答前确认每条证据仍属于当前 READY 修订。"""

        revision_ids = {str(item.managed_file_revision_id or "") for item in items if item.managed_file_revision_id}
        if not revision_ids:
            return False
        rows = (
            self.db.query(ManagedFileRevision.id)
            .join(ManagedFile, ManagedFile.id == ManagedFileRevision.managed_file_id)
            .join(ManagedRoot, ManagedRoot.id == ManagedFile.root_id)
            .filter(
                ManagedFileRevision.id.in_(revision_ids),
                ManagedFileRevision.is_current.is_(True),
                ManagedFileRevision.status == "READY",
                ManagedFile.status == "ACTIVE",
                ManagedRoot.enabled.is_(True),
            )
            .all()
        )
        return {str(row.id) for row in rows} == revision_ids

    def _source_revision_id_for_version(self, document_version_id: str) -> str | None:
        """读取逻辑源版本的修订关系，仅用于缓存回放的当前性校验。"""

        return self.db.query(ManagedFileRevision.id).filter(
            ManagedFileRevision.analysis_document_version_id == document_version_id,
            ManagedFileRevision.is_current.is_(True),
            ManagedFileRevision.status == "READY",
        ).scalar()

    def _deleted_selection(self, document_ids: list[str]) -> dict[str, Any] | None:
        """把明确指向回收站文件的附件或上下文转换为恢复提示。"""

        rows = (
            self.db.query(TrashEntry, WorkingCopy, DocumentVersion)
            .join(WorkingCopy, WorkingCopy.id == TrashEntry.working_copy_id)
            .join(DocumentVersion, DocumentVersion.id == TrashEntry.document_version_id)
            .filter(
                TrashEntry.workspace_id == self.workspace_id,
                TrashEntry.status == "ACTIVE",
                WorkingCopy.status == "TRASHED",
                WorkingCopy.document_id.in_(document_ids),
            )
            .order_by(TrashEntry.deleted_at.desc(), TrashEntry.id.asc())
            .all()
        )
        if not rows:
            return None
        return {
            "ok": True,
            "kind": "trash_restore_selection",
            "status": "NEEDS_CONFIRMATION",
            "message": "所选文件已删除。请选择需要恢复的文件后再读取正文。",
            "candidates": [
                {
                    "trash_entry_id": entry.id,
                    "filename": working_copy.filename,
                    "size_bytes": working_copy.size_bytes,
                    "version_number": version.version_number,
                    "deleted_at": entry.deleted_at.isoformat(),
                    "created_at": working_copy.created_at.isoformat(),
                }
                for entry, working_copy, version in rows
            ],
            "answer": "",
            "references": [],
        }

    def _same_name_ambiguity(
        self,
        rows: list[tuple[WorkingCopy, DocumentVersion]],
        explicit_ids: list[str],
        *,
        question: str,
    ) -> dict[str, Any] | None:
        """同名不同内容且用户未明确选择文件时停止回答。"""

        if explicit_ids:
            return None
        groups: dict[str, list[tuple[WorkingCopy, DocumentVersion]]] = defaultdict(list)
        for working_copy, version in rows:
            groups[working_copy.filename.casefold()].append((working_copy, version))
        ambiguous = [
            group
            for group in groups.values()
            if len(group) > 1 and len({version.sha256 for _, version in group}) > 1
        ]
        if not ambiguous:
            return None
        return self._create_file_selection(
            rows=[item for group in ambiguous for item in group],
            question=question,
            message="找到多个同名但内容不同的文件，请选择一份或多份后继续。",
        )

    def _no_evidence(
        self, *, question: str, mode: str, index_status: str, message: str,
        requirement_report: RequirementReport | None = None,
    ) -> dict[str, Any]:
        """返回明确无依据状态，不调用模型、不伪造引用。"""

        return {
            "ok": True,
            "kind": "evidence_answer",
            "status": "NO_EVIDENCE",
            "answer": message,
            "answer_id": None,
            "limitations": [],
            "references": [],
            "index_status": index_status,
            "question": question,
            "answer_mode": mode,
            **self._requirement_report_payload(requirement_report),
        }

    @staticmethod
    def _failure(code: str, message: str) -> dict[str, Any]:
        """返回可审计的阶段五业务失败。"""

        return {
            "ok": False,
            "kind": "evidence_answer",
            "status": "FAILED",
            "answer": message,
            "references": [],
            "error": {"code": code, "message": message},
        }

    def _log_completed(
        self,
        *,
        event: str,
        started_at: float,
        status: str,
        document_count: int,
        evidence_count: int,
        error_code: str | None = None,
        qa_answer_id: str | None = None,
        llm_call_count: int = 0,
    ) -> None:
        """记录不含问题、证据正文和回答正文的阶段五诊断事件。"""

        log_event(
            event,
            settings=self.settings,
            level="WARNING" if status in {"FAILED", "PARTIAL", "NO_EVIDENCE"} else "INFO",
            agent_run_id=self.agent_run_id,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            qa_answer_id=qa_answer_id,
            status=status,
            document_count=document_count,
            evidence_count=evidence_count,
            llm_call_count=llm_call_count,
            duration_ms=int((time.perf_counter() - started_at) * 1000),
            error_code=error_code,
            message="证据回答处理完成",
        )


def _normalize_number(value: str) -> str:
    """统一数字中的千分位，便于验证模型没有生成证据外数值。"""

    return str(value).replace(",", "")


def _normalize_requested_fields(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """复制已经通过 Tool schema 的字段，并再次限制服务层可消费的键。"""

    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in values[:40]:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key") or "").strip()
        label = " ".join(str(raw.get("label") or "").split()).strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key) or not label or key in seen:
            continue
        seen.add(key)
        normalized.append(
            {
                "key": key,
                "label": label[:80],
                "field_type": str(raw.get("field_type") or "string")[:40],
                "required": bool(raw.get("required", False)),
            }
        )
    return normalized


def _field_value_is_supported(*, value: str, evidence_items: list[EvidenceItem]) -> bool:
    """要求字段值能够逐字或按数字规范化回到所引证据。"""

    compact_value = re.sub(r"\s+", "", value)
    evidence_text = "\n".join(item.quote for item in evidence_items)
    compact_evidence = re.sub(r"\s+", "", evidence_text)
    if compact_value and compact_value in compact_evidence:
        return True
    value_numbers = {_normalize_number(item) for item in _NUMERIC_PATTERN.findall(value)}
    evidence_numbers = {
        _normalize_number(item) for item in _NUMERIC_PATTERN.findall(evidence_text)
    }
    numeric_residual = _NUMERIC_PATTERN.sub("", value)
    numeric_residual = re.sub(r"[\s￥¥元人民币,%％，。.]", "", numeric_residual)
    return (
        bool(value_numbers)
        and not numeric_residual
        and not (value_numbers - evidence_numbers)
    )


def _document_summary_evidence_quotes(summary: DocumentSummary) -> list[str]:
    """从持久化摘要契约中提取原文引用，摘要结论本身不能伪装成原文证据。"""

    payload = summary.summary_json if isinstance(summary.summary_json, dict) else {}
    quotes: list[str] = []
    for key_point in payload.get("key_points", []):
        if not isinstance(key_point, dict):
            continue
        for reference in key_point.get("evidence_refs", []):
            if not isinstance(reference, dict):
                continue
            quote = str(reference.get("quote") or "").strip()
            if quote and quote not in quotes:
                quotes.append(quote)
    return quotes


def _match_summary_quote_to_span(
    *,
    quote: str,
    spans: list[EvidenceSpan],
) -> EvidenceSpan | None:
    """把摘要保存的逐字引用映射回当前版本 EvidenceSpan。"""

    normalized_quote = re.sub(r"\s+", "", quote)
    if len(normalized_quote) < 4:
        return None
    for span in spans:
        normalized_span = re.sub(r"\s+", "", str(span.quote or ""))
        if normalized_quote in normalized_span or normalized_span in normalized_quote:
            return span
    return None


def _explicit_filename_from_question(question: str) -> str | None:
    """从自然语言中提取完整文件名，作为单文件读取的后端范围约束。"""

    normalized = unicodedata.normalize("NFKC", str(question or ""))
    suffix_pattern = "|".join(
        re.escape(value.lstrip("."))
        for value in sorted(_EXPLICIT_FILENAME_SUFFIXES, key=len, reverse=True)
    )
    match = re.search(
        rf"(?P<filename>[^/\\，。！？\r\n]+?\.(?:{suffix_pattern}))",
        normalized,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    candidate = match.group("filename").strip().strip("“”\"'《》【】")
    candidate = re.sub(
        r"^(?:请|麻烦)?(?:帮我)?(?:对|把|将)?\s*"
        r"(?:(?:完整|全面|详细|全文)?(?:总结|概括|讲解|说明|读取|解析)(?:一下)?)\s*",
        "",
        candidate,
    ).strip()
    # 正常提问常以“为什么/请问/关于”紧接完整文件名；正则需要先截到扩展名，
    # 因此在这里去掉固定问句前缀，避免把“为什么文件.docx”当成真实文件名。
    candidate = re.sub(
        r"^(?:为什么|为何|请问|关于|查看|打开|读取|总结|概括|解释|说明)\s*",
        "",
        candidate,
    ).strip()
    if not candidate or "/" in candidate or "\\" in candidate:
        return None
    suffix = next(
        (value for value in _EXPLICIT_FILENAME_SUFFIXES if candidate.casefold().endswith(value)),
        None,
    )
    return candidate if suffix else None


def _normalize_filename_identity(value: str) -> str:
    """统一文件名身份的 Unicode 与大小写，保留业务字符以避免误合并。"""

    return unicodedata.normalize("NFKC", str(value or "")).casefold()


def _split_filename_identity(value: str) -> tuple[str, str]:
    """拆分规范化名称的主体和扩展名，仅用于近似候选排序。"""

    stem, separator, extension = value.rpartition(".")
    if not separator:
        return value, ""
    return stem, f".{extension}"


def _model_question(question: str, *, mode: str) -> str:
    """将全文总结归一为稳定任务契约，避免同义措辞改变模型行为。"""

    return _FULL_SUMMARY_MODEL_QUESTION if mode == "FULL_SUMMARY" else question


def _strip_legacy_inline_reference_indexes(
    value: str,
    *,
    reference_indexes: set[int],
) -> str:
    """移除历史回答中的引用编号，避免旧缓存继续污染普通聊天正文。"""

    def replace(match: re.Match[str]) -> str:
        return "" if int(match.group(1)) in reference_indexes else match.group(0)

    # 只移除确实对应 AnswerReference 的历史编号，避免误删法规年份等普通正文内容。
    return re.sub(r"\[(\d+)\]", replace, str(value or ""))


def _public_evidence_quote(value: str) -> str:
    """把授权 EvidenceSpan 规范化为普通回执可展示的受限原文片段。"""

    normalized = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(normalized) <= _PUBLIC_EVIDENCE_QUOTE_MAX_CHARS:
        return normalized
    return f"{normalized[:_PUBLIC_EVIDENCE_QUOTE_MAX_CHARS].rstrip()}…"
