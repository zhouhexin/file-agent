"""解释独立聊天实验的受控 Python 条件，仅处理本轮证据统计。"""

import ast
from contextlib import contextmanager
from contextvars import ContextVar
import operator

from app.core.logging import log_event


_ORIGINAL_RULES = {"stop": "False", "retry": "False", "verify": "False", "memory": "False"}
_DELIVERY_RULES = {**_ORIGINAL_RULES, "route": "False", "retain_answer": "False"}
_REQUERY_RULES = {**_DELIVERY_RULES, "requery_incomplete": "False", "retain_partial_answer": "False"}
_SCOPE_RULES = {**_REQUERY_RULES, "preserve_read_scope": "False"}
DEFAULT_RULES = {**_SCOPE_RULES, **dict.fromkeys((
    "preserve_selected_scope", "retain_locked_partial", "requery_source_anchors", "recover_source_search",
    "review_source_coverage", "review_missing_points", "prefer_confirmed_missing",
), "False")}
_EVIDENCE_SIGNALS = {
    "partial", "failed", "grounded", "cited_documents", "requested_documents",
    "report_available", "evaluation_failed", "confirmed_missing", "unresolved_requirements",
    "attempts", "best_cited_documents", "repeat_observation", "retry_available",
}
RULE_SIGNALS = {
    **dict.fromkeys(_ORIGINAL_RULES, _EVIDENCE_SIGNALS),
    "route": {"strict_hits", "zero_results", "source_requery_available", "search_attempts"},
    "retain_answer": {"latest_failed", "latest_is_selection", "latest_cited_documents",
                      "prior_cited_documents", "prior_complete", "latest_complete"},
    "requery_incomplete": {"ready_files", "failed_files", "search_attempts", "index_failed"},
    "retain_partial_answer": {"latest_failed", "latest_is_selection", "latest_cited_documents",
                              "prior_cited_documents", "explicit_scope_locked", "same_tool_question"},
    "preserve_read_scope": {"prior_partial", "confirmed_missing", "unresolved_requirements", "planning_round"},
    "preserve_selected_scope": {"requested_documents", "prior_cited_documents", "planning_round"},
    "retain_locked_partial": {"requested_documents", "prior_cited_documents", "same_tool_question"},
    "requery_source_anchors": {"search_attempts", "index_failed", "ready_files"},
    "recover_source_search": {"provider_error", "response_invalid", "timed_out"},
    "review_source_coverage": _EVIDENCE_SIGNALS,
    "review_missing_points": _EVIDENCE_SIGNALS,
    "prefer_confirmed_missing": {"prior_confirmed_missing", "latest_confirmed_missing", "requested_documents"},
}
COMPARATORS = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
    ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}
_active = ContextVar("test_runtime_evolution", default=None)


def _parse(source, signals):
    """只接受有界的条件表达式，禁止函数调用、属性访问和外部运行依赖。"""
    if not isinstance(source, str) or not 1 <= len(source) <= 500:
        raise ValueError("RUNTIME_POLICY_EXPRESSION_INVALID")
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except (SyntaxError, ValueError):
        raise ValueError("RUNTIME_POLICY_EXPRESSION_INVALID") from None
    nodes = list(ast.walk(tree))
    if len(nodes) > 60:
        raise ValueError("RUNTIME_POLICY_EXPRESSION_INVALID")
    for node in nodes:
        if isinstance(node, ast.Constant) and (
            type(node.value) is bool or type(node.value) is int and 0 <= node.value <= 100
        ):
            continue
        if isinstance(node, ast.Name):
            if node.id not in signals:
                raise ValueError("RUNTIME_POLICY_SIGNAL_NOT_ALLOWED")
            continue
        if isinstance(node, (ast.Expression, ast.Load, ast.BoolOp, ast.And, ast.Or,
                             ast.UnaryOp, ast.Not, ast.IfExp, ast.Compare, *COMPARATORS)):
            continue
        raise ValueError("RUNTIME_POLICY_SYNTAX_NOT_ALLOWED")
    return tree.body


def normalize_rules(rules):
    """将候选转为稳定的源码形态，拒绝额外入口。"""
    if not isinstance(rules, dict) or not any(
        rules.keys() == defaults.keys()
        for defaults in (_ORIGINAL_RULES, _DELIVERY_RULES, _REQUERY_RULES, _SCOPE_RULES, DEFAULT_RULES)
    ):
        raise ValueError("RUNTIME_POLICY_RULES_INVALID")
    return {key: normalize_expression(key, source) for key, source in rules.items()}


def normalize_expression(key, source):
    """校验单条条件，使用它自己的信号白名单。"""
    return ast.unparse(_parse(source, RULE_SIGNALS[key]))


def _interpret(node, signals):
    """逐节点计算受控值，不使用 Python eval 或 exec。"""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return signals[node.id]
    if isinstance(node, ast.BoolOp):
        values = (_interpret(value, signals) for value in node.values)
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.UnaryOp):
        return not _interpret(node.operand, signals)
    if isinstance(node, ast.IfExp):
        branch = node.body if _interpret(node.test, signals) else node.orelse
        return _interpret(branch, signals)
    left = _interpret(node.left, signals)
    for op, comparator in zip(node.ops, node.comparators, strict=True):
        right = _interpret(comparator, signals)
        if not COMPARATORS[type(op)](left, right):
            return False
        left = right
    return True


@contextmanager
def activate_for_trial(rules):
    """仅由独立聊天子进程注入实验候选，离开本次任务后自动清除。"""
    parsed = {key: _parse(code, RULE_SIGNALS[key]) for key, code in (DEFAULT_RULES | normalize_rules(rules)).items()}
    token = _active.set(parsed)
    try:
        yield
    finally:
        _active.reset(token)


def _summary(output, inputs):
    """提供校验与范围统计，不把正文、引用 ID 或用户资料交给候选。"""
    report = output.get("requirement_report") or {}
    rows = report.get("requirements") or []
    requested = set(inputs.get("document_ids") or [])
    cited = {item.get("document_id") for item in output.get("references") or []
             if item.get("document_id") and item.get("evidence_items")}
    if requested:
        cited &= requested
    return {
        "partial": output.get("status") in {"PARTIAL", "NO_EVIDENCE"},
        "failed": output.get("ok") is False,
        "grounded": bool(cited),
        "cited_documents": len(cited),
        "requested_documents": len(requested),
        "report_available": report.get("status") in {"COMPLETED", "PARTIAL"},
        "evaluation_failed": report.get("status") == "EVALUATION_FAILED",
        "confirmed_missing": sum(
            row.get("status") == "UNSUPPORTED" and bool(row.get("missing_label")) for row in rows
        ),
        "unresolved_requirements": sum(
            row.get("status") == "UNCERTAIN"
            or (row.get("status") == "UNSUPPORTED" and not row.get("missing_label"))
            for row in rows
        ),
    }


def experiment_active():
    """只有持有测试候选的调用允许宿主启用受控补查。"""
    return _active.get() is not None


def policy_enabled(key):
    """仅在当前候选确实配置此条件时准备额外业务数据。"""
    rules = _active.get()
    return rules is not None and not (isinstance(rules[key], ast.Constant) and not rules[key].value)


def choose_after_search(*, strict_hits, source_requery_available, search_attempts):
    """宿主准备通过范围边界的选项后，候选决定是否执行既有检索或回答路径。"""
    selected = _interpret(_active.get()["route"], {
        "strict_hits": strict_hits, "zero_results": not strict_hits,
        "source_requery_available": source_requery_available, "search_attempts": search_attempts,
    })
    if selected:
        log_event("harness.runtime_policy.applied", status="COMPLETED",
                  routed_matched_documents=bool(strict_hits), retried_explicit_source=not strict_hits)
    return bool(selected)


def choose_incomplete_requery(*, ready_files, failed_files, search_attempts, index_failed):
    """对宿主已核验的零结果补搜机会，由候选条件决定是否执行。"""
    selected = _interpret(_active.get()["requery_incomplete"], {
        "ready_files": ready_files, "failed_files": failed_files,
        "search_attempts": search_attempts, "index_failed": index_failed,
    })
    if selected:
        log_event("harness.runtime_policy.applied", status="COMPLETED",
                  retried_explicit_source=True, retried_incomplete_search=True)
    return bool(selected)


def choose_preserved_read_scope(*, prior, prior_input, planning_round):
    """宿主已核实来源和版本，由候选选择是否继续沿用该范围。"""
    summary = _summary(prior, prior_input)
    selected = _interpret(_active.get()["preserve_read_scope"], {
        "prior_partial": summary["partial"], "confirmed_missing": summary["confirmed_missing"],
        "unresolved_requirements": summary["unresolved_requirements"], "planning_round": planning_round,
    })
    if selected:
        log_event("harness.runtime_policy.applied", status="COMPLETED", preserved_read_scope=True)
    return bool(selected)


def choose_flow_action(rule, signals):
    """只在宿主通过授权检查后计算候选条件，实际动作由调用处记录。"""
    return policy_enabled(rule) and bool(_interpret(_active.get()[rule], signals))


def choose_coverage_review(state, output, inputs, *, retry_available):
    """用实际核实状态在两种只读补查中选择，正文和缺失标签不交给条件。"""
    signals = _summary(output, inputs)
    attempts = [_summary(item["output_json"], item["input_json"]) for item in state.get("tool_invocations", [])
                if item.get("tool_name") == "evidence-answer" and item["output_json"].get("kind") == "evidence_answer"][-5:]
    signals.update(attempts=len(attempts), best_cited_documents=max(item["cited_documents"] for item in attempts),
                   repeat_observation=len(attempts) > 1 and attempts[-1] == attempts[-2], retry_available=retry_available)
    for rule in ("review_source_coverage", "review_missing_points"):
        if choose_flow_action(rule, signals):
            return rule
    return None


def choose_prior_answer(*, latest, prior, latest_coverage, prior_coverage, same_tool_question,
                        explicit_scope_locked, legacy_eligible):
    """用已验证的结果状态决定是否保留前一份完整回执。"""
    signals = {
        "latest_failed": latest.get("ok") is False or latest.get("status") in {"FAILED", "NO_EVIDENCE"},
        "latest_is_selection": latest.get("kind") == "file_selection",
        "latest_cited_documents": latest_coverage,
        "prior_cited_documents": prior_coverage,
    }
    selected = legacy_eligible and _interpret(_active.get()["retain_answer"], {
        **signals,
        "prior_complete": prior.get("status") == "COMPLETED",
        "latest_complete": latest.get("status") == "COMPLETED",
    })
    retained_partial = (
        not selected and prior.get("status") == "PARTIAL"
        and not latest_coverage and (signals["latest_failed"] or signals["latest_is_selection"])
        and _interpret(_active.get()["retain_partial_answer"], {
            **signals, "same_tool_question": same_tool_question, "explicit_scope_locked": explicit_scope_locked,
        })
    )
    if selected or retained_partial:
        log_event("harness.runtime_policy.applied", status="COMPLETED", retained_grounded_answer=True,
                  retained_partial_answer=bool(retained_partial))
    return bool(selected or retained_partial)


def observe_evidence(state, *, allow_replan, allow_retry):
    """根据已授权的运行选项返回停止、固定范围补查和受限观察。"""
    rules = _active.get()
    if rules is None:
        return False, False, {}
    attempts = [
        _summary(item["output_json"], item["input_json"])
        for item in state.get("tool_invocations", [])
        if item.get("tool_name") == "evidence-answer"
        and (item.get("output_json") or {}).get("kind") == "evidence_answer"
        and isinstance(item.get("input_json"), dict)
    ][-5:]
    if not attempts:
        return False, False, {}
    verification = attempts[-1]
    memory = {
        "attempts": len(attempts),
        "best_cited_documents": max(item["cited_documents"] for item in attempts),
        "repeat_observation": len(attempts) > 1 and verification == attempts[-2],
    }
    signals = {**verification, **memory, "retry_available": allow_retry}
    retry = allow_retry and bool(_interpret(rules["retry"], signals))
    stop = allow_replan and not retry and bool(_interpret(rules["stop"], signals))
    feedback = {}
    if allow_replan and not (stop or retry) and _interpret(rules["verify"], signals):
        feedback["evidence_verification"] = verification
    if allow_replan and not (stop or retry) and _interpret(rules["memory"], signals):
        feedback["evidence_attempts"] = memory
    if stop or retry or feedback:
        log_event("harness.runtime_policy.applied", status="COMPLETED",
                  stopped_replan=stop, retried_same_scope=retry,
                  verification_sent="evidence_verification" in feedback,
                  memory_sent="evidence_attempts" in feedback)
    return stop, retry, feedback
