"""让建议器从真实聊天结果迭代可运行条件，由独立评分器决定是否保留。"""

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field, StrictBool, ValidationError, ValidationInfo, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.agent.evolution_policy import DEFAULT_RULES, RULE_SIGNALS, normalize_expression, normalize_rules
from app.modules.evidence_evaluation.frozen_inputs import digest, write_new_json
from app.modules.evidence_evaluation.validator import EvaluationValidationError, validate_safe_text
from app.modules.evidence_harness import chat_e2e
from app.modules.evidence_harness.chat_e2e_feedback import build_feedback
from app.modules.evidence_harness.chat_e2e_scoring import Dataset, StrictInput
from app.modules.evidence_harness.executor import ExperimentStopped
from app.modules.evidence_harness.evolution_issues import build_issue_ledger, compact_issue_ledger, evaluate_hypothesis
from app.modules.evidence_harness.improvement.executor import Journal
from app.modules.evidence_harness.improvement.isolation import file_manifest
from app.modules.evidence_harness.optimizer import _directory
from app.modules.llm.client import LLMResponseError


PROMPT = """你负责改进文件智能体的实际运行代码。根据真实聊天的任务分、引用、工具轨迹和历轮实验判断下一步。
你的交付是一组可直接参与执行的 Python 条件，不能只给建议、改写规划提示或针对个别题特判。
判断哪里失效由你决定。PROPOSE 用 focus 选一条预期触发的规则、目标开发题和要改善的指标，reason 写明这一轮假设。
case_ids 只从 development_case_ids 选择。结果用相同题、相同重复编号的对照与候选来衡量，不改变整轮评分。
若 focus.rule 是 route，还须指定 route_action 为 READ_MATCHES 或 SOURCE_REQUERY，以便区分直接读正文和补搜。
start_from 从 starting_points 选择，默认 RETAINED。历史候选只作为试验起点，包含历史退步，不能自动留用。
只填写要改的 rules，未填写的规则沿用所选起点。可以配合修改多条规则，但每一份候选只有一个重点假设。
stop 为真时结束本次原本允许的证据重规划。verify 为真时把本次的证据覆盖及核实状态传给 planner。
retry 为真且 retry_available 时，宿主用完全相同的已授权文件和参数重跑一次现有证据步骤，优先于重规划。
memory 为真时把本次任务的历次证据尝试统计传给 planner。verify 和 memory 仅在继续重规划时执行。
route 为真且边界允许时，将已有严格命中转到正文回答，或用用户明确指定的来源条件补搜一次。
retain_answer 为真且边界允许时，允许复用本任务较早的有据回答。引用、正文和缺失清单使用同一条回执。
requery_incomplete 可以独立决定：搜索范围仍有可读文件、首次零结果且可用明确来源时，是否换一个受控检索计划。
index_failed 在此表示搜索范围含处理失败的文件，不等于指定文件本身不可读；索引等待仍由宿主处理。
retain_partial_answer 可以独立决定：后来的正文失败或退回冗余的选择卡且没有引用时，是否用早前核实的部分答复。
EVIDENCE_SCOPE_LOST 表示有主张通过校验的正文调用之后，下一次正文调用的文件范围变为未指定。
preserve_read_scope 仅处理未指定范围的后续正文计划。宿主确认这是用户指定的同一来源、前次只引用同一份有效文件时，
由条件决定是否继续按这份文件执行。prior_partial 表示前一次只答对了一部分，planning_round 是当前规划轮次。
preserve_selected_scope 能在后续遗漏范围时带回本轮用户已选的多份文件，范围和有效引用由宿主核对。
retain_locked_partial 允许在已锁定文件内先交付仍有效的部分回答，同时保留文件选择入口。
requery_source_anchors 可在零结果后改用来自用户原话的两个必需短语重新验证，只有唯一严格命中才进入正文。
recover_source_search 可在首轮模型调用特定失败时走用户明确来源的已有检索，不更换模型。
review_source_coverage 与 review_missing_points 分别选择逐来源或逐要点补查，一次任务最多一次。
prefer_confirmed_missing 可以选择较早且文件齐全的回执，前提是后一次核查仍认为同一要点缺少支持。
same_tool_question 表示工具问题字面一致。explicit_scope_locked 表示本次用户选择的全部附件与两次回答范围相同。
固定开关可填写 JSON true 或 false。其他条件填写字符串。前一轮未触发只能说明没有试到，不能断言效果不好。
每项条件只使用 rule_signals 中属于它的名字、布尔值、0 到 100 的整数、and/or/not、比较和条件表达式。
requested_documents 为模型传给现有工具的受控文件数，0 表示没有显式绑定。
confirmed_missing 表示已确认缺失；unresolved_requirements 或 evaluation_failed 不能当作已确认缺失。
repeat_observation 只表示连续两次可核对状态相同。它不证明结果正确。
issue_ledger.cases 按题号累计失败症状和诊断。latest 是最近有记录的一轮评分，issues 和 diagnostic_codes 按出现的聊天条数计数。
精简输入只含 regression、unresolved 和 diagnostic；regression 是同轮对照与候选的两个计数，未列的题仍参加复测。
discovered_methods 是真实复测中遇到的改法和逐题证据，指标顺序为对照再候选。组合候选里的提升与规则触发共同出现，
可用来提出下一轮假设。你可以复用或单独验证，不能据此认定某条规则已独立证明有效或整轮已通过。
优先读取 recent_attempts，它把最近的规则变更、实际触发与逐题结果绑在一起。recent_counterexample 是同一条件下较新的反向实测。
proposal_rejections 标明哪份提案被拒绝。若 decision 是 DUPLICATE，matched_trial 是相同候选此前的判定；你可换方案或 FINISH。
candidate_fact_gaps 是未通过的要点编号和原因。examples 只保留少量已知的数值和诊断；字段缺失表示未记录。
用 issue_ledger.rule_trials 区分写入候选和实际触发。轮次判定只评价整组候选，不能单凭它归因到某一条规则。
触发次数为 0 说明该改法没有在这些聊天中执行，不能据此判定效果。
ANSWER_POINT_NOT_MATCHED 只说明当前评分未匹配该要点；费用等确认缺失项看 MISSING_NOTICE_NOT_MATCHED。
STOPPED_AT_FILE_LIST 说明正文题停在文件列表。route 与 requery_incomplete 在检索后运行，先确定触发条件。
retain_answer 只能选择同一问题、同一授权文件范围且版本仍有效的先前答案，真正的文件或权限歧义由宿主处理。
允许修正、撤回和换方向。
读取前几轮历史，有失败或无收益时尝试其他假设。根据收获判断何时 FINISH，不需要请求人确认。
已经完整复测的候选请尝试新改法。标记为 INCONCLUSIVE 的复测可能受时间上限影响，
不能据此判失败，可以重新验证该假设。
若 issue_ledger.recent_rejections 有提案错误，请核对规则名和允许的信号，再决定是否继续。
若 proposal_rejections 有本轮拒绝，当前还没开始复测。按对应规则的 rule_signals 修正，或选择 FINISH。
requery_incomplete 的语法示例是 "ready_files > 0 and index_failed"。是否启用及采用什么条件由你决定。
不要绕过 Tools、Skills、文件范围、证据校验或评分。请只返回 output_schema 约定的对象。
PROPOSE 结构示例：{"decision":"PROPOSE","start_from":"RETAINED","rules":{"verify":true},
"focus":{"rule":"verify","case_ids":["从 development_case_ids 选择"],"metric":"facts"},"reason":"预期提供核实状态后遗漏减少"}。
不提出候选时返回 {"decision":"FINISH","rules":null,"reason":"没有值得复测的改法"}。"""


class Limits(chat_e2e.Budget):
    """整个实验授权；建议次数、聊天数和时间都跨轮累计。"""

    max_total_requests: int = Field(default=3, ge=1, le=8)
    max_rounds: int | None = Field(default=None, ge=1, le=8)
    max_no_gain: int = Field(default=2, ge=1, le=8)
    repetitions: int = Field(default=2, ge=2, le=5)


class RuleChanges(StrictInput):
    """每个字段只接受该规则自己的运行信号。"""

    stop: str | StrictBool | None = None
    retry: str | StrictBool | None = None
    verify: str | StrictBool | None = None
    memory: str | StrictBool | None = None
    route: str | StrictBool | None = None
    retain_answer: str | StrictBool | None = None
    requery_incomplete: str | StrictBool | None = None
    retain_partial_answer: str | StrictBool | None = None
    preserve_read_scope: str | StrictBool | None = None
    preserve_selected_scope: str | StrictBool | None = None
    retain_locked_partial: str | StrictBool | None = None
    requery_source_anchors: str | StrictBool | None = None
    recover_source_search: str | StrictBool | None = None
    review_source_coverage: str | StrictBool | None = None
    review_missing_points: str | StrictBool | None = None
    prefer_confirmed_missing: str | StrictBool | None = None

    @field_validator("*")
    @classmethod
    def check_expression(cls, value, info: ValidationInfo):
        """错误绑定到具体的规则，表达式不进入诊断。"""
        if value is None:
            return None
        source = str(value) if isinstance(value, bool) else value
        try:
            return normalize_expression(info.field_name, source)
        except ValueError as exc:
            code = exc.args[0]
            raise PydanticCustomError(code, code) from None


class Hypothesis(StrictInput):
    """每轮只验一条主假设，目标题、动作和对照指标都能独立回读。"""

    rule: str = Field(min_length=1, max_length=40)
    case_ids: list[str] = Field(min_length=1, max_length=4)
    metric: Literal["full", "facts", "grounded", "all_sources"]
    route_action: Literal["READ_MATCHES", "SOURCE_REQUERY"] | None = None


class Proposal(StrictInput):
    """模型给出规则改动或结束决定。"""

    decision: Literal["PROPOSE", "FINISH"]
    rules: RuleChanges | None = None
    focus: Hypothesis | None = None
    start_from: str = Field(default="RETAINED", pattern=r"^(?:RETAINED|BASELINE|T[1-9][0-9]{0,5})$")
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def check_reason(cls, value):
        """只保存足够简短且通过敏感内容检查的说明。"""
        try:
            validate_safe_text(value)
        except EvaluationValidationError:
            raise PydanticCustomError("UNSAFE_OUTPUT", "UNSAFE_OUTPUT") from None
        return value

    @model_validator(mode="after")
    def check_rules(self):
        """提案至少提交一项，结束决定不应附带规则。"""
        if self.decision == "PROPOSE" and (self.rules is None or not self.rules.model_dump(exclude_none=True)):
            raise PydanticCustomError("RUNTIME_EVOLUTION_RULE_CHANGE_REQUIRED", "RUNTIME_EVOLUTION_RULE_CHANGE_REQUIRED")
        if self.decision == "PROPOSE" and self.focus is None:
            raise PydanticCustomError("RUNTIME_EVOLUTION_FOCUS_REQUIRED", "RUNTIME_EVOLUTION_FOCUS_REQUIRED")
        if self.decision == "FINISH" and (self.rules is not None or self.focus is not None):
            raise PydanticCustomError("RUNTIME_EVOLUTION_FINISH_REQUIRES_NULL_RULES", "RUNTIME_EVOLUTION_FINISH_REQUIRES_NULL_RULES")
        return self


def _proposal_diagnostic(error: ValidationError):
    """只记录已知协议字段和错误类型，不保存模型输入、未知键或异常全文。"""
    result = []
    for entry in error.errors(include_input=False, include_url=False, include_context=False)[:20]:
        location = entry["loc"]
        path = [location[0] if location[0] in Proposal.model_fields else "<unrecognized-field>"] if location else []
        if path == ["rules"] and len(location) > 1:
            path.append(location[1] if location[1] in RULE_SIGNALS else "<unrecognized-rule>")
        if path == ["focus"] and len(location) > 1:
            path.append(location[1] if location[1] in Hypothesis.model_fields else "<unrecognized-field>")
        result.append({"field_path": path, "error_type": entry["type"]})
    return result


def _code_ref():
    """锁定候选解释器、业务主链和评分所在的可信源码。"""
    source = Path(__file__).resolve().parents[2]
    entries = {}
    for file in source.rglob("*"):
        if file.suffix in {".py", ".json"} and "tests" not in file.relative_to(source).parts:
            entries[file.relative_to(source).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    return digest(entries)


def _advisor_payload(ledger, retained, remaining, proposal_rejections=(), *, compact_feedback=False, starting_points=None):
    """模型只读取累计问题摘要，逐条轨迹和回查路径留在宿主。"""
    payload = {"rule_signals": {key: sorted(names) for key, names in RULE_SIGNALS.items()},
               "issue_ledger": (compact_issue_ledger(ledger) if compact_feedback else
                                {key: value for key, value in ledger.items() if key != "archive_refs"}),
               "retained_rules": DEFAULT_RULES | retained.get("runtime_rules", {}),
               "development_case_ids": sorted(ledger["cases"]),
               "starting_points": starting_points or {"RETAINED": "retained_rules", "BASELINE": "all rules False"},
               "remaining_rounds_including_current": remaining, "output_schema": Proposal.model_json_schema()}
    if proposal_rejections:
        payload["proposal_rejections"] = [{key: value for key, value in entry.items() if key != "policy_ref"}
                                          for entry in proposal_rejections[-2:]]
    if compact_feedback and ledger.get("discovered_methods"):
        payload["discovered_methods"] = ledger["discovered_methods"]
    if compact_feedback:
        for key in ("recent_attempts", "recent_rejections"):
            if ledger.get(key):
                payload[key] = ledger[key]
    return payload


def _starting_points(ledger, history, retained, tested):
    """只提供经过封存复算的候选作为规则起点，短编号不授予任何新的执行权限。"""
    points = {"RETAINED": {"rules": retained.get("runtime_rules", {}), "decision": "CURRENT_BEST"},
              "BASELINE": {"rules": {}, "decision": "ORIGINAL_BASELINE"}}
    evidence_orders = [item["order"] for method in ledger["discovered_methods"] for item in reversed(method["observations"])]
    recent_orders = [entry["order"] for entry in reversed(ledger["recent_attempts"])]
    for order in dict.fromkeys(evidence_orders + recent_orders):
        if len(points) >= 6:
            break
        entry = history[order - 1]
        rules = entry["rules"]
        if (digest(DEFAULT_RULES | rules) in tested
            and entry["decision"] not in {"BLOCKED", "INCONCLUSIVE"}):
            points[f"T{order}"] = {"rules": {key: value for key, value in rules.items() if value != "False"},
                                  "decision": entry["decision"]}
    return points


def _decision(report):
    """复用独立评分，检查实际生效；候选成本改善需要逐次交付完全一致。"""
    if report["stage"] != "COMPLETED" or report["decision"] in {"BLOCKED", "INCONCLUSIVE", "REGRESSION"}:
        return report["decision"]
    pairs = {}
    for row in report["rows"]:
        pairs.setdefault(row["case_id"], {}).setdefault(row["repetition"], {})[row["arm"]] = row
    if not any(pair["candidate"].get("runtime_policy_applications") for trials in pairs.values()
               for pair in trials.values()):
        return "NOT_APPLIED"
    keys = ("expected_documents_matched", "facts_satisfied", "grounded_answer_visible")
    for trials in pairs.values():
        baseline = [pair["control"] for pair in trials.values()]
        candidate = [pair["candidate"] for pair in trials.values()]
        if any(sum(row[key] for row in candidate) < sum(row[key] for row in baseline) for key in keys):
            return "REGRESSION"
        if any(sum(row["grade"] == grade for row in candidate) > sum(row["grade"] == grade for row in baseline)
               for grade in ("RUN_FAILED", "INCOMPLETE")):
            return "REGRESSION"
        if sum(row["grade"] == "FULL" for row in candidate) < sum(row["grade"] == "FULL" for row in baseline):
            return "REGRESSION"
    if report["decision"] == "IMPROVED":
        return "IMPROVED"
    all_pairs = [pair for trials in pairs.values() for pair in trials.values()]
    if all(all(pair["control"][key] == pair["candidate"][key] for key in (*keys, "grade", "issues"))
           for pair in all_pairs) and (
        sum(len(pair["candidate"]["tools"]) for pair in all_pairs)
        < sum(len(pair["control"]["tools"]) for pair in all_pairs)
    ):
        return "EFFICIENCY_GAIN"
    return "NO_GAIN"


def _prior_proposal_rejection(row):
    """只从封存结果恢复解释器的固定诊断，不把任意字段带回模型。"""
    codes = ("RUNTIME_POLICY_SIDE_EFFECT_OR_UNKNOWN_SIGNAL", "RUNTIME_POLICY_SIGNAL_NOT_ALLOWED",
             "RUNTIME_POLICY_SYNTAX_NOT_ALLOWED", "RUNTIME_POLICY_EXPRESSION_INVALID")
    errors = []
    for rule in RULE_SIGNALS:
        for code in codes:
            diagnostic = {"field_path": ["rules", rule], "error_type": code}
            if diagnostic in row.get("validation_errors", []):
                errors.append(diagnostic)
    if not errors or type(row.get("round_id")) is not int or not 1 <= row["round_id"] <= 8:
        return None
    return {"round_id": row["round_id"], "decision": "INVALID_PROPOSAL", "origin": "PREVIOUS_EXPERIMENT",
            "validation_errors": errors}


def _load_prior_rounds(path, *, output, meta, baseline, visited=()):
    """重新核验旧实验与真实回执，重建同源开发反馈，不使用旧建议对成败的主观解释。"""
    if path is None:
        return [], set(), None
    prior = _directory(path)
    if prior in visited:
        raise ValueError("RUNTIME_EVOLUTION_HISTORY_CYCLE")
    if prior.is_relative_to(output) or output.is_relative_to(prior):
        raise ValueError("RUNTIME_EVOLUTION_EXPERIMENT_OVERLAP")
    prior_summary = compare(prior)
    source = chat_e2e._record(prior / "source.json")
    if source["baseline"] != baseline or any(
        source[key] != meta[key] for key in ("dataset_ref", "model", "document_versions")
    ):
        raise ValueError("RUNTIME_EVOLUTION_HISTORY_PROFILE_MISMATCH")
    experiment_ref = str(prior.relative_to(chat_e2e.TEST_ROOT))
    history, finished = [], set()
    if link := source.get("history"):
        ancestor = _directory(chat_e2e.TEST_ROOT / link["experiment"])
        if digest(chat_e2e._record(ancestor / "integrity.json")) != link["integrity_ref"]:
            raise ValueError("RUNTIME_EVOLUTION_ARTIFACT_CHANGED")
        history, finished, _ = _load_prior_rounds(ancestor, output=output, meta=meta, baseline=baseline,
                                                 visited=(*visited, prior))
    for row in prior_summary["rounds"]:
        round_dir = prior / f"round-{row['round_id']:02d}"
        saved = chat_e2e._record(round_dir / "decision.json")
        saved_rejections = saved.get("proposal_rejections", [])
        common = {"source_experiment": experiment_ref, "proposal_rejections": saved_rejections}
        if row["decision"] == "INVALID_PROPOSAL" and not saved_rejections:
            if rejection := _prior_proposal_rejection(row):
                history.append({**rejection, **common})
            continue
        if "recorded" not in row:
            if row["decision"] == "DUPLICATE" and not saved_rejections:
                matched = next(({"order": order, "decision": previous["decision"]}
                                for order, previous in reversed(list(enumerate(history, 1)))
                                if "feedback" in previous and previous.get("policy_ref") == row.get("policy_ref")), {})
                history.append({**row, **common, "matched_trial": matched})
            elif saved_rejections:
                history.append({**row, **common})
            continue
        trial = round_dir / "retest"
        trial_meta = chat_e2e._record(trial / "experiment.json")
        report = chat_e2e.compare(trial)
        if report["split"] != "DEVELOPMENT" or any(
            trial_meta[key] != meta[key] for key in ("dataset_ref", "model", "document_versions")
        ):
            raise ValueError("RUNTIME_EVOLUTION_HISTORY_PROFILE_MISMATCH")
        rules = normalize_rules(trial_meta["profiles"]["candidate"]["runtime_rules"])
        if digest(rules) != row["policy_ref"]:
            raise ValueError("RUNTIME_EVOLUTION_HISTORY_PROFILE_MISMATCH")
        history.append({**row, **common, "origin": "PREVIOUS_EXPERIMENT", "rules": rules,
                        **{key: saved[key] for key in ("start_from", "changes_from_start", "focus", "hypothesis_result") if key in saved},
                        "control_rules": trial_meta["profiles"]["control"].get("runtime_rules", {}),
                        "execution_stage": report["stage"], "feedback": build_feedback(trial, report, read_record=chat_e2e._record)})
        if report["stage"] == "COMPLETED" and report["recorded"] == report["planned"]:
            # 旧版不含新增条件时等价于两项关闭，保留旧散列并避免重复试验。
            finished.add(digest(DEFAULT_RULES | rules))
    recorded_rounds = {f"round-{row['round_id']:02d}" for row in prior_summary["rounds"]}
    for index in range(1, 9):
        name = f"round-{index:02d}"
        if name in recorded_rounds:
            continue
        paths = sorted((prior / name / "proposal-rejections").glob("*.json"))
        if paths:
            # 建议调用中断时拒绝已经逐笔封存，复测未开始的事实仍可进入后续记忆。
            history.append({"round_id": index, "decision": prior_summary["stage"], "source_experiment": experiment_ref,
                            "proposal_rejections": [chat_e2e._record(path) for path in paths]})
    return history, finished, {
        "experiment": experiment_ref,
        "integrity_ref": digest(chat_e2e._record(prior / "integrity.json")),
    }


def _request_proposal(journal, backend, *, child, index, available, ledger, retained, remaining, compact_feedback, seen,
                      starting_points):
    """重复和校验失败只消耗建议次数，同一轮可继续改写直到预算结束。"""
    rejections = []
    for attempt in range(1, available + 1):
        raw = journal.call(backend, role="ADVISOR", round_id=index, system_prompt=PROMPT,
            user_payload=_advisor_payload(ledger, retained, remaining, rejections, compact_feedback=compact_feedback,
                                          starting_points=starting_points))
        try:
            proposal = Proposal.model_validate(raw)
        except ValidationError as exc:
            rejection = {"attempt": attempt, "decision": "INVALID_PROPOSAL", "validation_errors": _proposal_diagnostic(exc)}
        else:
            if proposal.decision == "FINISH":
                return proposal, None, rejections
            issue = _validate_candidate_focus(proposal, ledger, starting_points)
            if issue:
                rejection = {"attempt": attempt, "decision": "INVALID_PROPOSAL", "validation_errors": [issue]}
            else:
                rules = DEFAULT_RULES | starting_points[proposal.start_from]["rules"] | proposal.rules.model_dump(exclude_none=True)
                ref = digest(rules)
                if ref not in seen:
                    return proposal, rules, rejections
                rejection = {"attempt": attempt, "decision": "DUPLICATE", "policy_ref": ref, "matched_trial": seen[ref]}
        write_new_json(child / "proposal-rejections" / f"{attempt:02d}.json", rejection)
        rejections.append(rejection)
    return None, None, rejections


def _validate_candidate_focus(proposal, ledger, starting_points):
    """验证目标题和起点来自宿主允许的范围，重点规则在本轮能实际运行。"""
    if proposal.start_from not in starting_points:
        return {"field_path": ["start_from"], "error_type": "UNKNOWN_STARTING_POINT"}
    focus = proposal.focus
    cases = set(focus.case_ids)
    if len(cases) != len(focus.case_ids) or not cases <= ledger["cases"].keys():
        return {"field_path": ["focus", "case_ids"], "error_type": "UNKNOWN_OR_DUPLICATE_DEVELOPMENT_CASE"}
    rules = starting_points[proposal.start_from]["rules"] | proposal.rules.model_dump(exclude_none=True)
    if focus.rule not in RULE_SIGNALS or rules.get(focus.rule, "False") == "False":
        return {"field_path": ["focus", "rule"], "error_type": "FOCUS_RULE_NOT_ENABLED"}
    if (focus.rule == "route") != (focus.route_action is not None):
        return {"field_path": ["focus", "route_action"], "error_type": "FOCUS_ROUTE_ACTION_MISMATCH"}
    return None


def run(*, experiment, output, settings, budget, holdout_path=None, history_path=None, live=False,
        compact_feedback=False, backend=None, trial=None):
    """一次启动后自主提交、配对复测和迭代，预算耗尽时保留所有中间结果。"""
    source = _directory(experiment)
    output = _directory(output)
    if source.is_relative_to(output) or output.is_relative_to(source):
        raise ValueError("RUNTIME_EVOLUTION_EXPERIMENT_OVERLAP")
    previous = chat_e2e.compare(source)
    meta = chat_e2e._record(source / "experiment.json")
    dataset = Dataset.model_validate(chat_e2e._record(source / "dataset.json"))
    output, chats_per_round = chat_e2e._check(dataset, output, budget, settings)
    if previous["split"] != "DEVELOPMENT" or previous["stage"] != "COMPLETED" or previous["recorded"] != previous["planned"]:
        raise ValueError("RUNTIME_EVOLUTION_COMPLETE_DEVELOPMENT_REQUIRED")
    if meta["model"] != chat_e2e._model_identity(settings):
        raise ValueError("CHAT_E2E_MODEL_PROFILE_CHANGED")
    baseline = meta["profiles"]["candidate"]
    if baseline["kind"] not in {"SNAPSHOT", "EXPERIMENT"} or "runtime_rules" in baseline:
        raise ValueError("RUNTIME_EVOLUTION_ADAPTIVE_BASELINE_REQUIRED")
    prior_history, previously_tested, prior_ref = _load_prior_rounds(
        history_path, output=output, meta=meta, baseline=baseline,
    )
    holdout = chat_e2e._load_dataset(holdout_path) if holdout_path is not None else None
    holdout_chats = 0
    if holdout is not None:
        if holdout.split != "HOLDOUT":
            raise ValueError("RUNTIME_EVOLUTION_HOLDOUT_REQUIRED")
        chat_e2e.require_disjoint_chat_inputs(dataset, holdout)
        holdout_chats = len(holdout.cases) * budget.repetitions * 2
    planned = min(budget.max_rounds or budget.max_total_requests, budget.max_total_requests,
                  (budget.max_chats - holdout_chats) // chats_per_round)
    if planned < 1:
        raise ValueError("RUNTIME_EVOLUTION_CHAT_BUDGET_TOO_SMALL")
    advisor_limit = budget.max_total_requests if budget.max_rounds is not None else planned
    initial_feedback = build_feedback(source, previous, read_record=chat_e2e._record)
    issue_ledger = build_issue_ledger(initial_feedback, prior_history)
    feedback_mode = "COMPACT" if compact_feedback else "FULL_ISSUE_LEDGER"
    if not live:
        points = _starting_points(issue_ledger, prior_history, baseline, previously_tested)
        payload = _advisor_payload(issue_ledger, baseline, planned, compact_feedback=compact_feedback, starting_points=points)
        return {"stage": "CHECK_PASSED", "max_rounds": planned, "chats_per_round": chats_per_round,
                "max_planned_chats": planned * chats_per_round + holdout_chats,
                "reserved_holdout_chats": holdout_chats, "max_advisor_requests": advisor_limit,
                "prior_rounds": len(prior_history), "feedback_chats": issue_ledger["observed_chats"],
                "feedback_cases": len(issue_ledger["cases"]),
                "advisor_feedback_cases": len(payload["issue_ledger"]["cases"]), "advisor_feedback_mode": feedback_mode,
                "starting_points": list(points),
                "advisor_input_chars": len(PROMPT) + len(str(payload)),
                "model_calls": 0}

    from app.modules.llm.chat_client import build_chat_llm_client

    if chat_e2e._current_versions(dataset, settings) != meta["document_versions"]:
        raise ValueError("CHAT_E2E_DOCUMENT_VERSION_CHANGED")
    holdout_versions = chat_e2e._current_versions(holdout, settings) if holdout is not None else None
    code_ref = _code_ref()
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    output_ref = str(output.relative_to(chat_e2e.TEST_ROOT))
    journal = Journal(output, budget, profile_ref=digest(meta["model"]))
    write_new_json(output / "source.json", {"baseline": baseline, "dataset_ref": meta["dataset_ref"],
        "model": meta["model"], "document_versions": meta["document_versions"], "host_code_ref": code_ref,
        "holdout_ref": digest(holdout.model_dump(mode="json")) if holdout is not None else None,
        "holdout_document_versions": holdout_versions,
        "history": prior_ref, "advisor_feedback_mode": feedback_mode,
        "source_experiment": str(source.relative_to(chat_e2e.TEST_ROOT)), "budget": budget.model_dump()})
    write_new_json(output / "issue-ledger-start.json", issue_ledger)
    history, retained, retained_round = [], baseline, None
    seen = {digest(DEFAULT_RULES): {"decision": "UNCHANGED_BASELINE"}}
    for order, entry in enumerate(prior_history, 1):
        if "feedback" in entry:
            ref = digest(DEFAULT_RULES | entry["rules"])
            if ref in previously_tested:
                seen[ref] = {"order": order, "decision": entry["decision"]}
    consecutive, reserved_chats = 0, 0
    stage, stop = "COMPLETED", "ROUND_OR_CHAT_BUDGET_REACHED"
    holdout_result = None
    try:
        for index in range(1, planned + 1):
            available = advisor_limit - journal.used
            if available <= 0:
                stop = "ADVISOR_REQUEST_LIMIT_REACHED"
                break
            if _code_ref() != code_ref:
                raise ExperimentStopped("RUNTIME_EVOLUTION_HOST_CODE_CHANGED")
            if chat_e2e._current_versions(dataset, settings) != meta["document_versions"]:
                raise ExperimentStopped("CHAT_E2E_DOCUMENT_VERSION_CHANGED")
            child = output / f"round-{index:02d}"
            remaining_rounds = planned - index + 1
            points = _starting_points(issue_ledger, [*prior_history, *history], retained, seen)
            proposal, rules, rejections = _request_proposal(journal, backend or build_chat_llm_client(settings), child=child,
                index=index, available=available, ledger=issue_ledger, retained=retained, remaining=remaining_rounds,
                compact_feedback=compact_feedback, seen=seen, starting_points=points)
            if proposal is None:
                stop = "ADVISOR_REQUEST_LIMIT_REACHED"
                row = {"round_id": index, **{key: value for key, value in rejections[-1].items() if key != "attempt"}}
            else:
                write_new_json(child / "proposal.json", {**proposal.model_dump(exclude_none=True), "rules": rules})
                if proposal.decision == "FINISH":
                    stop = "ADVISOR_FINISHED"
                    row = {"round_id": index, "decision": "FINISH", "reason": proposal.reason}
                else:
                    ref = digest(rules)
                    base_rules = DEFAULT_RULES | points[proposal.start_from]["rules"]
                    row = {"round_id": index, "policy_ref": ref, "rules": rules, "hypothesis": proposal.reason,
                           "control_rules": retained.get("runtime_rules", {}), "focus": proposal.focus.model_dump(),
                           "start_from": proposal.start_from, "starting_policy_ref": digest(base_rules),
                           "changes_from_start": {key: value for key, value in rules.items() if value != base_rules[key]}}
                    candidate = {**baseline, "runtime_rules": rules}
                    write_new_json(child / "candidate.json", {"profile": candidate, "profile_ref": digest(candidate)})
                    remaining = int(journal.remaining())
                    if remaining < 63:
                        raise ExperimentStopped("ACTIVE_TIME_BUDGET_EXHAUSTED")
                    reserved_chats += chats_per_round
                    report = chat_e2e.run(dataset=dataset, output=child / "retest", control=retained,
                        candidate=candidate, settings=settings, budget=chat_e2e.Budget(
                            repetitions=budget.repetitions, max_chats=chats_per_round, max_active_seconds=remaining,
                        ), live=True, trial=trial)
                    if _code_ref() != code_ref:
                        raise ExperimentStopped("RUNTIME_EVOLUTION_HOST_CODE_CHANGED")
                    row.update(decision=_decision(report), recorded=report["recorded"],
                               feedback=build_feedback(child / "retest", report, read_record=chat_e2e._record))
                    row["hypothesis_result"] = evaluate_hypothesis(row["focus"], row["feedback"], row["decision"])
                    seen[ref] = {"order": len(prior_history) + index, "decision": row["decision"]}
                    if row["decision"] in {"IMPROVED", "EFFICIENCY_GAIN"}:
                        retained, retained_round = candidate, index
                    if report["stage"] != "COMPLETED":
                        stage, stop = report["stage"], report["stop_reason"]
            if rejections:
                row["proposal_rejections"] = rejections
            history.append({**row, "source_experiment": output_ref})
            write_new_json(child / "decision.json", row)
            issue_ledger = build_issue_ledger(initial_feedback, [*prior_history, *history])
            write_new_json(child / "issue-ledger.json", issue_ledger)
            if stage != "COMPLETED" or proposal is None or proposal.decision == "FINISH":
                break
            consecutive = 0 if retained_round == index else consecutive + 1
            if consecutive >= budget.max_no_gain:
                stop = "NO_GAIN_LIMIT_REACHED"
                break
        if stage == "COMPLETED" and holdout is not None and retained_round is not None:
            # 此时开发循环已结束，保留题结果不会回流到建议器。
            if chat_e2e._current_versions(holdout, settings) != holdout_versions:
                raise ExperimentStopped("CHAT_E2E_DOCUMENT_VERSION_CHANGED")
            remaining = int(journal.remaining())
            if remaining < 63:
                raise ExperimentStopped("ACTIVE_TIME_BUDGET_EXHAUSTED")
            reserved_chats += holdout_chats
            verification = chat_e2e.run(dataset=holdout, output=output / "holdout", control=baseline,
                candidate=retained, settings=settings, budget=chat_e2e.Budget(
                    repetitions=budget.repetitions, max_chats=holdout_chats, max_active_seconds=remaining,
                ), live=True, trial=trial)
            if _code_ref() != code_ref:
                raise ExperimentStopped("RUNTIME_EVOLUTION_HOST_CODE_CHANGED")
            holdout_result = {"decision": _decision(verification), "recorded": verification["recorded"]}
            if verification["stage"] != "COMPLETED":
                stage, stop = verification["stage"], verification["stop_reason"]
    except ExperimentStopped as exc:
        stage, stop = "STOPPED", str(exc)
    except LLMResponseError:
        stage, stop = "FAILED", "RUNTIME_EVOLUTION_ADVISOR_FAILED"
    except KeyboardInterrupt:
        stage, stop = "INTERRUPTED", "USER_INTERRUPTED"
    except Exception:
        stage, stop = "FAILED", "RUNTIME_EVOLUTION_EXECUTION_FAILED"
    summary = {"stage": stage, "stop_reason": stop, "rounds": [
        {key: row[key] for key in ("round_id", "decision", "policy_ref", "recorded", "validation_errors", "start_from", "focus", "hypothesis_result") if key in row}
        for row in history], "retained_round": retained_round, "retained_profile": retained,
        "holdout": holdout_result,
        "advisor_requests": journal.used, "reserved_chats": reserved_chats,
        "elapsed_ms": journal.elapsed(), "automatically_adopted": False}
    write_new_json(output / "summary.json", summary)
    write_new_json(output / "issue-ledger.json", issue_ledger)
    write_new_json(output / "integrity.json", file_manifest(output))
    return summary


def compare(output):
    """零模型调用重核封存结果和独立聊天评分。"""
    output = _directory(output)
    manifest = file_manifest(output)
    manifest.pop("integrity.json", None)
    if manifest != chat_e2e._record(output / "integrity.json"):
        raise ValueError("RUNTIME_EVOLUTION_ARTIFACT_CHANGED")
    summary = chat_e2e._record(output / "summary.json")
    for row in summary["rounds"]:
        if "recorded" not in row:
            continue
        report = chat_e2e.compare(output / f"round-{row['round_id']:02d}" / "retest")
        if _decision(report) != row["decision"] or report["recorded"] != row["recorded"]:
            raise ValueError("RUNTIME_EVOLUTION_COMPARISON_CHANGED")
        if "hypothesis_result" in row:
            feedback = build_feedback(output / f"round-{row['round_id']:02d}" / "retest", report, read_record=chat_e2e._record)
            if evaluate_hypothesis(row["focus"], feedback, row["decision"]) != row["hypothesis_result"]:
                raise ValueError("RUNTIME_EVOLUTION_HYPOTHESIS_COMPARISON_CHANGED")
    if summary["holdout"] is not None:
        report = chat_e2e.compare(output / "holdout")
        if {"decision": _decision(report), "recorded": report["recorded"]} != summary["holdout"]:
            raise ValueError("RUNTIME_EVOLUTION_COMPARISON_CHANGED")
    return summary
