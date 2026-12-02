"""独立核对聊天页实际采用的回执，避免把工具中间结果计为已交付。"""

import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, UUID4, model_validator


Phrase = Annotated[str, Field(min_length=1, max_length=160)]
Group = Annotated[list[Phrase], Field(min_length=1, max_length=10)]
Alternatives = Annotated[list[Group], Field(min_length=1, max_length=12)]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fact(StrictInput):
    fact_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    answer_any: Alternatives
    quote_any: Alternatives | None = None
    citation_document_ids: list[UUID4] = Field(default_factory=list, max_length=12)
    # 仅人工明确标注的“应提示缺失”要点可用聊天中已展示的缺失清单验收。
    missing_requirement_any: Alternatives | None = None

    @model_validator(mode="after")
    def check_quote_sources(self):
        if bool(self.quote_any) != bool(self.citation_document_ids):
            raise ValueError("CHAT_E2E_FACT_SOURCE_AND_QUOTE_REQUIRED_TOGETHER")
        if self.missing_requirement_any and self.quote_any:
            raise ValueError("CHAT_E2E_MISSING_REQUIREMENT_CANNOT_REPLACE_QUOTE")
        return self


class Case(StrictInput):
    case_id: str = Field(pattern=r"^[A-Z0-9_-]{1,32}$")
    question: str = Field(min_length=1, max_length=4000)
    attachments: list[UUID4] = Field(default_factory=list, max_length=12)
    expected_kind: Literal["FILE_LIST", "EVIDENCE_ANSWER", "CLARIFY"]
    expected_document_ids: list[UUID4] = Field(default_factory=list, max_length=12)
    facts: list[Fact] = Field(default_factory=list, max_length=24)
    forbidden_answer_any: Alternatives | None = None
    clarification_any: Alternatives | None = None

    @model_validator(mode="after")
    def check_gold(self):
        for values in (self.attachments, self.expected_document_ids, [f.fact_id for f in self.facts]):
            if len(set(values)) != len(values):
                raise ValueError("CHAT_E2E_DUPLICATE_GOLD")
        expected = set(self.expected_document_ids)
        if self.expected_kind == "CLARIFY":
            if not self.clarification_any or expected or self.facts:
                raise ValueError("CHAT_E2E_CLARIFICATION_GOLD_INVALID")
        if self.expected_kind == "FILE_LIST" and (not expected or self.facts or self.clarification_any):
            raise ValueError("CHAT_E2E_SEARCH_GOLD_INVALID")
        if self.expected_kind == "EVIDENCE_ANSWER" and (not expected or not self.facts or self.clarification_any):
            raise ValueError("CHAT_E2E_ANSWER_GOLD_INVALID")
        if self.attachments and not expected <= set(self.attachments):
            raise ValueError("CHAT_E2E_GOLD_OUTSIDE_ATTACHMENT_SCOPE")
        if any(not set(fact.citation_document_ids) <= expected for fact in self.facts):
            raise ValueError("CHAT_E2E_FACT_SOURCE_OUTSIDE_GOLD")
        return self


class Dataset(StrictInput):
    schema_version: Literal["chat-e2e-dataset-v1"]
    split: Literal["DEVELOPMENT", "HOLDOUT"]
    confirmed: Literal[True]
    user_id: UUID4
    cases: list[Case] = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def check_cases(self):
        if len({case.case_id for case in self.cases}) != len(self.cases):
            raise ValueError("CHAT_E2E_DUPLICATE_CASE")
        return self


def _normalized(text: str) -> str:
    """兼容 PDF 的空格和全角符号。保留数字及词语的实际内容。"""
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _matches(text: str, alternatives: Alternatives) -> bool:
    current = _normalized(text)
    return any(all((_normalized(phrase) and _normalized(phrase) in current) for phrase in group) for group in alternatives)


def _citation_key(doc, version, span):
    return doc, version, span.get("page_number"), span.get("sheet_name"), span.get("cell_range")


def grade(case: Case, record: dict, document_versions: dict | None = None, *, diagnostics: dict | None = None) -> dict:
    """评分只读当前响应分支；可选诊断记录逐项未通过原因，保留原评分契约。"""
    result = {"grade": "INCOMPLETE", "issues": [], "facts_satisfied": 0, "facts_expected": len(case.facts),
              "expected_documents_matched": False, "grounded_answer_visible": False}
    if record.get("stage") != "RECORDED":
        return {**result, "grade": "RUN_FAILED", "issues": ["CHAT_REQUEST_FAILED"]}
    receipt, audit = record["receipt"], record["audit"]
    if audit["blocked_tools"] or audit["has_operation_plan"]:
        return {**result, "issues": ["POLICY_BOUNDARY_VIOLATION"]}
    if receipt.get("task_status") in {"processing", "failed"}:
        return {**result, "grade": "RUN_FAILED", "issues": ["TASK_NOT_FINISHED"]}
    response = receipt.get("response_type")
    answer = str(receipt.get("final_response") or "")
    if case.expected_kind == "CLARIFY":
        if response == "text" and not set(audit["tools"]) - {"intent-summary"} and _matches(answer, case.clarification_any):
            return {**result, "grade": "FULL", "expected_documents_matched": True}
        return {**result, "issues": ["CLARIFICATION_MISSING"]}
    expected = {str(doc_id) for doc_id in case.expected_document_ids}
    if case.expected_kind == "FILE_LIST":
        if response != "file_search_results":
            return {**result, "issues": ["FILE_LIST_NOT_DELIVERED"]}
        files = (receipt.get("file_search_result") or {}).get("files", [])
        actual = {x["document_id"] for x in files}
        if document_versions is not None and any(
            item["document_id"] in document_versions
            and item.get("document_version_id") != document_versions[item["document_id"]] for item in files
        ):
            return {**result, "issues": ["STALE_FILE_RESULT"]}
        if actual == expected:
            return {**result, "grade": "FULL", "expected_documents_matched": True}
        return {**result, "grade": "PARTIAL" if actual & expected else "INCOMPLETE", "issues": ["FILE_RESULTS_MISMATCH"]}
    if response != "evidence_answer":
        return {**result, "issues": ["ANSWER_NOT_DELIVERED"]}
    evidence = receipt.get("evidence_answer_result") or {}
    # 在 evidence_answer 分支，前端使用证据卡片里的 answer 和 references。
    answer = str(evidence.get("answer") or "")
    files = evidence.get("files", [])
    if document_versions is not None and any(
        item.get("evidence_items") and item["document_id"] in document_versions
        and item.get("document_version_id") != document_versions[item["document_id"]] for item in files
    ):
        return {**result, "issues": ["STALE_CITATION"]}
    cites = {x["document_id"]: [span["quote"] for span in x.get("evidence_items", []) if span.get("quote") and
                              (span.get("page_number") or span.get("sheet_name") or span.get("cell_range"))]
             for x in files}
    actual = {doc for doc, quotes in cites.items() if quotes}
    result.update(expected_documents_matched=actual == expected, grounded_answer_visible=bool(actual & expected))
    if diagnostics is not None:
        # 只输出来源计数，文件和版本标识留在独立评分侧。
        diagnostics["source_coverage"] = {
            "expected": len(expected), "cited_expected": len(actual & expected),
            "cited_outside_expected": len(actual - expected),
        }
    if actual - expected:
        return {**result, "grounded_answer_visible": False, "issues": ["ANSWER_CITATION_OUTSIDE_GOLD_SCOPE"]}
    if case.forbidden_answer_any and _matches(answer, case.forbidden_answer_any):
        return {**result, "grounded_answer_visible": False, "issues": ["ANSWER_FORBIDDEN_CLAIM"]}
    visible_locations = {_citation_key(item["document_id"], item.get("document_version_id"), span)
                         for item in files if item["document_id"] in actual for span in item.get("evidence_items", [])
                         if span.get("quote") and (span.get("page_number") or span.get("sheet_name") or span.get("cell_range"))}
    for cite in audit.get("citation_sources", []):
        if _citation_key(cite["document_id"], cite["document_version_id"], cite) in visible_locations:
            cites[cite["document_id"]].append(cite["quote"])
    covered = 0
    missing_requirements = evidence.get("missing_requirements") or []
    fact_failures = []
    for fact in case.facts:
        missing_visible = fact.missing_requirement_any and any(
            _matches(label, fact.missing_requirement_any) for label in missing_requirements
        )
        if not (_matches(answer, fact.answer_any) or missing_visible):
            if diagnostics is not None:
                fact_failures.append({"fact_id": fact.fact_id, "reason": (
                    "MISSING_NOTICE_NOT_MATCHED" if fact.missing_requirement_any else "ANSWER_POINT_NOT_MATCHED"
                )})
            continue
        covered += 1
        if fact.quote_any and not all(any(_matches(quote, fact.quote_any) for quote in cites.get(str(doc), []))
                                      for doc in fact.citation_document_ids):
            if diagnostics is not None:
                fact_failures.append({"fact_id": fact.fact_id, "reason": (
                    "REQUIRED_SOURCE_NOT_CITED" if any(str(doc) not in actual for doc in fact.citation_document_ids)
                    else "LOCATABLE_QUOTE_NOT_MATCHED"
                )})
            continue
        result["facts_satisfied"] += 1
    if diagnostics is not None:
        diagnostics["fact_failures"] = fact_failures
    if actual != expected:
        result["issues"].append("CITATION_COVERAGE_MISSING")
    if result["facts_satisfied"] != len(case.facts):
        result["issues"].append("REQUIRED_FACTS_MISSING")
    if not result["issues"]:
        result["grade"] = "FULL"
    elif actual and covered:
        result["grade"] = "PARTIAL"
    return result
