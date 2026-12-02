"""只解释受控策略和已记录的工具结果。回放不会执行业务 Tool。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Outcome = Literal["COMPLETED", "PARTIAL", "NO_EVIDENCE", "NEEDS_FILE_SELECTION", "FAILED"]
AttemptLimit = Annotated[int, Field(ge=1, le=8)]
CaseId = Annotated[str, Field(pattern=r"^D[0-9]{3}$")]
AnswerSelection = Literal["LATEST", "LATEST_SUPPORTED", "COMPLETE_THEN_PARTIAL"]
FileSelection = Literal["ANY_RECORDED", "UNRESOLVED_ONLY"]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Policy(StrictInput):
    attempt_limit: AttemptLimit
    stop_on: list[Outcome] = Field(max_length=5)
    answer_selection: AnswerSelection
    file_selection: FileSelection

    @model_validator(mode="after")
    def validate_unique_outcomes(self):
        if len(set(self.stop_on)) != len(self.stop_on):
            raise ValueError("MULTI_ROUND_DUPLICATE_STOP_OUTCOME")
        return self


class AllowedPolicies(StrictInput):
    attempt_limit: list[AttemptLimit] = Field(min_length=1, max_length=8)
    stop_on: list[list[Outcome]] = Field(min_length=1, max_length=16)
    answer_selection: list[AnswerSelection] = Field(min_length=1, max_length=3)
    file_selection: list[FileSelection] = Field(min_length=1, max_length=2)

    def check(self, policy: Policy) -> None:
        """停条件是集合，改变顺序不能产生一个新权限。"""
        if (policy.attempt_limit not in self.attempt_limit
            or set(policy.stop_on) not in [set(items) for items in self.stop_on]
            or policy.answer_selection not in self.answer_selection
            or policy.file_selection not in self.file_selection):
            raise ValueError("MULTI_ROUND_POLICY_OUTSIDE_BOUNDARY")


class Boundary(StrictInput):
    schema_version: Literal["multi-round-boundary-v1"]
    baseline: Policy
    allowed: AllowedPolicies

    @model_validator(mode="after")
    def validate_boundary(self):
        self.allowed.check(self.baseline)
        return self


class Attempt(StrictInput):
    outcome: Outcome
    may_continue: bool
    has_validated_answer: bool
    scope_resolved: bool

    @model_validator(mode="after")
    def validate_state(self):
        if self.has_validated_answer and self.outcome not in {"COMPLETED", "PARTIAL"}:
            raise ValueError("MULTI_ROUND_ANSWER_STATUS_MISMATCH")
        if not self.scope_resolved and (self.may_continue or self.has_validated_answer):
            raise ValueError("MULTI_ROUND_SCOPE_UNRESOLVED")
        return self


class DevelopmentCase(StrictInput):
    case_id: CaseId
    attempts: list[Attempt] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_trajectory(self):
        if not all(a.may_continue for a in self.attempts[:-1]) or self.attempts[-1].may_continue:
            raise ValueError("MULTI_ROUND_INCOMPLETE_OR_IMPOSSIBLE_TRACE")
        return self


class DevelopmentTraces(StrictInput):
    schema_version: Literal["multi-round-development-v1"]
    scope: Literal["DEVELOPMENT_ONLY"]
    cases: list[DevelopmentCase] = Field(min_length=1, max_length=60)


class Expected(StrictInput):
    case_id: CaseId
    attempts_used: AttemptLimit | None = None
    answer_at: AttemptLimit | None = None
    needs_file_selection: bool | None = None

    @model_validator(mode="after")
    def validate_expectation(self):
        if self.model_fields_set <= {"case_id"} or any(
            name in self.model_fields_set and getattr(self, name) is None
            for name in ("attempts_used", "needs_file_selection")
        ):
            raise ValueError("MULTI_ROUND_EXPECTED_FIELDS_INVALID")
        return self


class Rubric(StrictInput):
    schema_version: Literal["multi-round-rubric-v1"]
    cases: list[Expected] = Field(min_length=1, max_length=60)


def observe(policy: Policy, case: DevelopmentCase) -> dict:
    """答案序号只定位已经通过校验的尝试，不生成或拼接结论。"""
    attempts = []
    for attempt in case.attempts[:policy.attempt_limit]:
        attempts.append(attempt)
        if not attempt.may_continue or attempt.outcome in policy.stop_on:
            break
    last = attempts[-1]
    needs_selection = not last.scope_resolved
    if policy.file_selection == "ANY_RECORDED":
        needs_selection |= any(a.outcome == "NEEDS_FILE_SELECTION" for a in attempts)

    answer_at = None
    if last.scope_resolved:
        usable = [(i, a) for i, a in enumerate(attempts, 1) if a.has_validated_answer]
        if policy.answer_selection == "LATEST":
            answer_at = len(attempts) if last.has_validated_answer else None
        elif policy.answer_selection == "LATEST_SUPPORTED" and usable:
            answer_at = usable[-1][0]
        elif usable:
            answer_at = max(usable, key=lambda item: (item[1].outcome == "COMPLETED", item[0]))[0]
    return {"attempts_used": len(attempts), "answer_at": answer_at, "needs_file_selection": needs_selection}


def score(policy: Policy, development: DevelopmentTraces, rubric: Rubric) -> dict:
    """只按操作者给出的字段评分，保持每次候选使用同一批题。"""
    expected = {item.case_id: item.model_dump(exclude={"case_id"}, exclude_unset=True) for item in rubric.cases}
    case_ids = {case.case_id for case in development.cases}
    if set(expected) != case_ids or len(expected) != len(rubric.cases) or len(case_ids) != len(development.cases):
        raise ValueError("MULTI_ROUND_RUBRIC_CASE_MISMATCH")
    rows = []
    for case in development.cases:
        actual = observe(policy, case)
        mismatches = sorted(name for name, value in expected[case.case_id].items() if actual[name] != value)
        rows.append({"case_id": case.case_id, "actual": actual, "mismatches": mismatches, "passed": not mismatches})
    return {"passed": sum(row["passed"] for row in rows), "planned": len(rows), "rows": rows}
