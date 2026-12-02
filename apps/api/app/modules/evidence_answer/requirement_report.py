"""从本次证据评估生成逐项审计和受限的用户缺失清单。"""

from typing import Literal

from pydantic import Field

from app.modules.evidence_evaluation.schemas import CheckStatus, EvidenceID, EvaluationResult, ShortText, StrictModel


class RequirementCoverage(StrictModel):
    """保留检查器判断及引用，公开时只用经过后端复核的问题原话。"""

    requirement_id: str = Field(pattern=r"^r[1-8]$")
    text: ShortText
    status: Literal["SUPPORTED", "UNSUPPORTED", "UNCERTAIN"]
    evidence_ids: list[EvidenceID] = Field(max_length=12)
    missing_label: str | None = Field(default=None, min_length=2, max_length=100)


class RequirementReport(StrictModel):
    """本轮内部审计；仅安全投影后的缺失要点可以穿过普通用户回执。"""

    status: CheckStatus
    requirements: list[RequirementCoverage] = Field(default_factory=list, max_length=8)

    def missing_requirements(self) -> list[str]:
        """按原检查顺序取确认缺失项，去掉重复标签。"""
        if self.status not in {"COMPLETED", "PARTIAL"}:
            return []
        return list(dict.fromkeys(
            item.missing_label for item in self.requirements
            if item.status == "UNSUPPORTED" and item.missing_label is not None
        ))


def build_requirement_report(
    result: EvaluationResult, *, question: str, index_status: str,
) -> RequirementReport:
    """在索引与版本可核实时，才把模型对本次证据的缺失判断作为用户提示。"""
    version, semantic = result.version_check, result.semantic_check
    can_confirm_missing = (
        index_status == "INDEX_READY"
        and version.status in {"COMPLETED", "PARTIAL"}
        and not set(version.limitations) - {"BUSINESS_VALIDITY_NOT_VERIFIED", "TEMPORAL_FOCUS_UNKNOWN"}
        and semantic.status in {"COMPLETED", "PARTIAL"}
        and not set(semantic.limitations) - {"REQUIREMENT_UNCERTAIN", "CROSS_BATCH_CONFLICT_NOT_EVALUATED"}
        and not any(issue.type in {"CONFLICT", "OUTDATED"} for issue in result.issues)
    )
    confirmed = {
        text
        for issue in semantic.issues
        if issue.type == "MISSING" and issue.reason_code == "REQUIRED_FACT_UNSUPPORTED"
        for text in issue.missing_requirements
    } if can_confirm_missing else set()
    rows = []
    for item in semantic.requirements:
        # 只用用户自己问过的连续文本，避免把证据包或模型补写的结论转成提示。
        label = item.text.strip()
        rows.append(RequirementCoverage(
            requirement_id=item.requirement_id,
            text=item.text,
            status=item.status,
            evidence_ids=item.evidence_ids,
            missing_label=label if (
                item.status == "UNSUPPORTED" and item.text in confirmed
                and 2 <= len(label) <= 100 and label in question
            ) else None,
        ))
    if result.evaluation_status == "EVALUATION_FAILED":
        status = "EVALUATION_FAILED"
    elif semantic.status == "NOT_EVALUATED":
        status = "NOT_EVALUATED"
    else:
        status = result.evaluation_status
    if status == "COMPLETED" and not can_confirm_missing:
        status = "PARTIAL"
    return RequirementReport(status=status, requirements=rows)
