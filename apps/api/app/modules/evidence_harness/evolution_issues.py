"""从封存的开发反馈整理问题清单，建议器只接收必要的统计和诊断。"""

from collections import Counter, defaultdict

from app.modules.agent.evolution_policy import DEFAULT_RULES


_RULE_EFFECTS = {
    "stop": "stopped_replan", "retry": "retried_same_scope", "verify": "verification_sent", "memory": "memory_sent",
    "route": "routed_matched_documents", "retain_answer": "retained_grounded_answer",
    "requery_incomplete": "retried_incomplete_search", "retain_partial_answer": "retained_partial_answer",
    "preserve_read_scope": "preserved_read_scope", "preserve_selected_scope": "preserved_selected_scope",
    "retain_locked_partial": "retained_locked_partial", "requery_source_anchors": "requeried_source_anchors",
    "recover_source_search": "recovered_source_search", "review_source_coverage": "review_source_coverage",
    "review_missing_points": "review_missing_points", "prefer_confirmed_missing": "preferred_confirmed_missing",
}
_COMPACT_PRIORITY = (
    "EVIDENCE_SCOPE_LOST", "SEARCH_FILTERED_TO_ZERO", "ANSWER_RETURNED_FILE_SELECTION",
    "MISSING_NOTICE_NOT_MATCHED", "CITATION_COVERAGE_MISSING", "STOPPED_AT_FILE_LIST",
    "CLAIM_VALIDATION_REJECTED", "REQUIRED_FACTS_MISSING", "ANSWER_NOT_DELIVERED",
)
_DISCOVERY_METRICS = ("full", "facts", "grounded", "all_sources")


def _top(counter, limit):
    """优先保留频繁出现的项，同次数按名称稳定排序。"""
    return dict(sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:limit])


def _row_signals(row):
    """每条聊天只计一次同类问题，保留支撑诊断的少量计数。"""
    issues = set(row["issues"])
    details = {}
    codes = {item["error_code"] for item in row.get("tool_failures", []) if item.get("error_code")}
    codes.update(row.get("runtime_errors", []))
    if row.get("worker_error"):
        codes.add(row["worker_error"])
    if row.get("delivery_gap"):
        issues.add(row["delivery_gap"])
    if row["response_type"] == "file_selection" and row["expected_kind"] == "EVIDENCE_ANSWER":
        issues.add("ANSWER_RETURNED_FILE_SELECTION")
    if losses := row.get("evidence_scope_losses"):
        issues.add("EVIDENCE_SCOPE_LOST")
        details["scope_loss"] = losses[-1]
    for event in row["runtime_events"]:
        if event.get("raw_result_count", 0) > 0 and event.get("accepted_result_count") == 0:
            issues.add("SEARCH_FILTERED_TO_ZERO")
            details["search_filter"] = {key: event[key] for key in ("raw_result_count", "accepted_result_count")}
        if event.get("claim_rejections"):
            issues.add("CLAIM_VALIDATION_REJECTED")
            codes.update(event["claim_rejections"])
        codes.update(code for code in event.get("error_codes", []) if code not in {"NO_CHUNK_RESULTS", "NO_PREPARABLE_DEPENDENCY"})
        if errors := event.get("model_errors"):
            error = errors[-1]
            issues.add("MODEL_OR_EVALUATION_ERROR")
            codes.add(error["category"])
            details["model_error"] = {key: error[key] for key in ("category", "stage", "http_status") if key in error}
            if parse_outcome := (error.get("response_shape") or {}).get("parse_outcome"):
                details["model_error"]["parse_outcome"] = parse_outcome
    for fact in row.get("fact_failures", []):
        if fact["reason"] == "MISSING_NOTICE_NOT_MATCHED":
            issues.add(fact["reason"])
    return issues, codes, details


def _case_score(rows):
    """只保留与逐题对照直接相关的端到端计数。"""
    return {
        "trials": len(rows), "full": sum(row["grade"] == "FULL" for row in rows),
        "incomplete": sum(row["grade"] in {"INCOMPLETE", "RUN_FAILED"} for row in rows),
        "facts": sum(row["facts_satisfied"] for row in rows), "expected_facts": sum(row["facts_expected"] for row in rows),
        "grounded": sum(row["grounded_answer_visible"] for row in rows),
        "all_sources": sum(row["expected_documents_matched"] for row in rows),
    }


def _rule_hits(rule, counts):
    """拆开两条规则共用的日志计数，保证本轮假设的实际触发可复算。"""
    hits = counts.get(_RULE_EFFECTS[rule], 0)
    if rule == "route":
        return hits + max(0, counts.get("retried_explicit_source", 0) - counts.get("retried_incomplete_search", 0))
    if rule == "retain_answer":
        return max(0, hits - counts.get("retained_partial_answer", 0))
    return hits


def _focus_triggered(focus, row):
    """route 的两种动作各用自己的日志，避免补搜被算成直接读正文。"""
    counts = row["rule_effects"]
    if focus.get("route_action") == "READ_MATCHES":
        return counts.get("routed_matched_documents", 0) > 0
    if focus.get("route_action") == "SOURCE_REQUERY":
        return counts.get("retried_explicit_source", 0) > counts.get("retried_incomplete_search", 0)
    return _rule_hits(focus["rule"], counts) > 0


def evaluate_hypothesis(focus, feedback, decision):
    """只比较目标动作触发时对应的配对复测，整轮独立评分仍另行保存。"""
    pairs = defaultdict(dict)
    for row in feedback:
        pairs[row["case_id"], row["repetition"]][row["arm"]] = row
    targets, blocks = {}, defaultdict(set)
    for (case, _), pair in pairs.items():
        for arm, row in pair.items():
            if row.get("blocked_tool_count") or "POLICY_BOUNDARY_VIOLATION" in row["issues"]:
                blocks[case, arm].update(row.get("blocked_tools", []))
    for case in focus["case_ids"]:
        paired = [pair for (key, _), pair in pairs.items() if key == case and set(pair) == {"control", "candidate"}]
        triggered = [pair for pair in paired if _focus_triggered(focus, pair["candidate"])]
        targets[case] = {"paired": len(paired), "triggered": len(triggered), "score_when_triggered": [
            _case_score([pair[arm] for pair in triggered])[focus["metric"]] for arm in ("control", "candidate")
        ]}
    changes = [item["score_when_triggered"] for item in targets.values() if item["triggered"]]
    if decision in {"BLOCKED", "INCONCLUSIVE"}:
        status = decision
    elif not changes:
        status = "NOT_TRIGGERED"
    elif any(candidate < control for control, candidate in changes):
        status = "TRIGGERED_WITH_REGRESSION"
    elif any(candidate > control for control, candidate in changes):
        status = "TRIGGERED_WITH_IMPROVEMENT"
    else:
        status = "TRIGGERED_NO_GAIN"
    return {"status": status, "targets": targets, "blocked_cases": [
        {"case_id": case, "arm": arm, "tools": sorted(names)} for (case, arm), names in sorted(blocks.items())
    ]}


def _latest_case(arms, order, issues):
    """只有双方记录数一致才标出逐题退步，未完成轮次的原计数照常保留。"""
    scores = {arm: _case_score(rows) for arm, rows in arms.items()}
    entry = {"order": order, "candidate_issues": _top(issues, 5), **scores}
    control, candidate = scores.get("control"), scores.get("candidate")
    if control and candidate and control["trials"] == candidate["trials"]:
        regressions = [key for key in ("full", "facts", "grounded", "all_sources") if candidate[key] < control[key]]
        if candidate["incomplete"] > control["incomplete"]:
            regressions.append("incomplete")
        if regressions:
            entry["regressed_metrics"] = regressions
    return entry


def _rule_stats(stats, entry, order):
    """分别统计候选启用和实际触发，避免把重叠日志记到错误的规则。"""
    counts = Counter()
    for row in entry["feedback"]:
        if row["arm"] == "candidate":
            counts.update(row["rule_effects"])
    for rule, condition in entry.get("rules", {}).items():
        if condition == "False":
            continue
        hits = _rule_hits(rule, counts)
        stat = stats[rule]
        stat["tested_rounds"] += 1
        stat["triggered_rounds"] += int(hits > 0)
        stat["triggered"] += hits
        stat["last_test"] = {"order": order, "condition": condition, "triggered": hits, "round_decision": entry["decision"]}


def _changed_scores(score, keys):
    """用对照和候选两个原值表达变化。"""
    return {key: [score["control"][key], score["candidate"][key]] for key in keys}


def _attempt_memory(entry, order, scores):
    """按一次真实复测绑定规则差异、触发和结果，避免把跨轮观察错误归给同一候选。"""
    control = DEFAULT_RULES | entry.get("control_rules", {})
    proposed = DEFAULT_RULES | entry.get("rules", {})
    effects = Counter()
    for row in entry["feedback"]:
        if row["arm"] == "candidate":
            effects.update(row["rule_effects"])
    regressions = {case: _changed_scores(scores[case], scores[case]["regressed_metrics"])
                   for case in sorted(scores) if scores[case].get("regressed_metrics")}
    improvements = {}
    for case, score in sorted(scores.items()):
        a, b = score.get("control"), score.get("candidate")
        if a and b and a["trials"] == b["trials"]:
            if changes := [key for key in _DISCOVERY_METRICS if b[key] > a[key]]:
                improvements[case] = _changed_scores(score, changes)
    return {"order": order, "decision": entry["decision"], "recorded": len(entry["feedback"]),
            "starting_rules": {key: value for key, value in control.items() if value != "False"},
            "changed_rules": {key: value for key, value in proposed.items() if value != control[key]},
            "rule_effects": {key: value for key, value in effects.items() if value},
            "regressions": dict(list(regressions.items())[:4]), "improvements": dict(list(improvements.items())[:2]),
            **{key: entry[key] for key in ("start_from", "changes_from_start", "focus", "hypothesis_result") if key in entry}}


def _record_discoveries(discoveries, counterexamples, entry, order, arms, latest):
    """只记录同一题在配对复测中有改善且动作确实重复触发的线索。"""
    if entry["decision"] not in {"IMPROVED", "REGRESSION", "EFFICIENCY_GAIN", "NO_GAIN"}:
        return
    other_regressions = sorted(case for case, score in latest.items() if score.get("regressed_metrics"))
    for case, score in latest.items():
        control = {row["repetition"]: row for row in arms.get((case, "control"), [])}
        candidate = {row["repetition"]: row for row in arms.get((case, "candidate"), [])}
        if not control or control.keys() != candidate.keys():
            continue
        if regressions := score.get("regressed_metrics"):
            for rule, effect in _RULE_EFFECTS.items():
                condition = entry.get("rules", {}).get(rule, "False")
                hits = sum(row["rule_effects"].get(effect, 0) > 0 for row in candidate.values())
                if hits and any(item["condition"] == condition for item in discoveries.get((effect, case), [])):
                    counterexamples[effect, case, condition] = {"order": order, "condition": condition,
                        "active_rules": sorted(key for key, value in entry["rules"].items() if value != "False"),
                        "triggered": hits, "round_decision": entry["decision"], "regressed_metrics": _changed_scores(score, regressions)}
            continue
        changes = _changed_scores(score, [key for key in _DISCOVERY_METRICS if score["candidate"][key] > score["control"][key]])
        if not changes:
            continue
        improved = set()
        for number, row in candidate.items():
            before, after = _case_score([control[number]]), _case_score([row])
            if any(after[key] > before[key] for key in changes):
                improved.add(number)
        for rule, effect in _RULE_EFFECTS.items():
            condition = entry.get("rules", {}).get(rule, "False")
            if condition == "False" or rule in {"verify", "memory"}:
                continue  # 观察和记忆的计数仍在完整清单，短段优先提供直接改变执行的动作。
            triggered = {number for number, row in candidate.items() if row["rule_effects"].get(effect, 0) > 0}
            if len(triggered) < 2 or not triggered & improved:
                continue
            discoveries[effect, case].append({"order": order, "condition": condition, "triggered": len(triggered),
                "trials": len(candidate), "improved_metrics": changes, "round_decision": entry["decision"],
                "other_regressed_cases": [value for value in other_regressions if value != case][:3]})


def _discovery_summary(discoveries, counterexamples):
    """每种动作优先保留近期且有重复观察的题，限制进入建议器的条数。"""
    result = {}
    ordered = sorted(discoveries.items(), key=lambda item: (-item[1][-1]["order"], -len(item[1]), *item[0]))
    for (effect, case), observations in ordered:
        if effect in result:
            continue
        method = {"action": effect, "case_id": case, "observations": observations[-2:]}
        opposing = [counter for item in observations[-2:]
                    if (counter := counterexamples.get((effect, case, item["condition"]))) and counter["order"] > item["order"]]
        if opposing:
            method["recent_counterexample"] = max(opposing, key=lambda item: item["order"])
        result[effect] = method
    return list(result.values())[:4]


def build_issue_ledger(initial_feedback, history):
    """同一冻结开发集的所有题目均入账，历史增加只累加计数，不追加逐条日志。"""
    totals = defaultdict(Counter)
    codes = defaultdict(Counter)
    facts = defaultdict(Counter)
    examples = defaultdict(dict)
    discoveries = defaultdict(list)
    counterexamples = {}
    attempts = []
    latest = {}
    tested = {name: {"tested_rounds": 0, "triggered_rounds": 0, "triggered": 0} for name in DEFAULT_RULES}
    rounds, rejections, archived_sources = [], [], []
    chats = 0
    batches = [{"round_id": 0, "decision": "BASELINE", "feedback": initial_feedback}, *history]
    for order, entry in enumerate(batches):
        if entry.get("source_experiment"):
            archived_sources.append({"order": order, "experiment": entry["source_experiment"], "round_id": entry["round_id"]})
        for rejection in entry.get("proposal_rejections", []):
            rejections.append({"order": order, **{key: rejection[key] for key in ("attempt", "decision", "matched_trial") if key in rejection},
                               **({"errors": rejection["validation_errors"][:4]} if "validation_errors" in rejection else {})})
        if "feedback" not in entry:
            if entry.get("validation_errors"):
                if not entry.get("proposal_rejections"):
                    rejections.append({"order": order, "errors": entry["validation_errors"][:4]})
            elif entry["decision"] == "DUPLICATE" and not entry.get("proposal_rejections"):
                rejections.append({"order": order, "decision": "DUPLICATE", "matched_trial": entry.get("matched_trial", {})})
            rounds.append({"order": order, "decision": entry["decision"]})
            continue
        rows = entry["feedback"]
        chats += len(rows)
        arms = defaultdict(list)
        candidate_issues = defaultdict(Counter)
        for row in rows:
            case, arm = row["case_id"], row["arm"]
            arms[case, arm].append(row)
            signs, errors, details = _row_signals(row)
            totals[case].update(signs)
            codes[case].update(errors)
            if arm == "candidate":
                facts[case].update({f'{fact["fact_id"]}:{fact["reason"]}' for fact in row.get("fact_failures", [])})
                candidate_issues[case].update(signs)
            for key, detail in details.items():
                examples[case][key] = {"order": order, "arm": arm, "repetition": row["repetition"], **detail}
        round_scores = {}
        for case in {key[0] for key in arms}:
            round_scores[case] = _latest_case({arm: arms[case, arm] for arm in ("control", "candidate") if (case, arm) in arms},
                                             order, candidate_issues[case])
        latest.update(round_scores)
        if order > 0:
            _rule_stats(tested, entry, order)
            _record_discoveries(discoveries, counterexamples, entry, order, arms, round_scores)
            attempts.append(_attempt_memory(entry, order, round_scores))
            rounds.append({"order": order, "decision": entry["decision"], "recorded": len(rows)})
    return {
        "schema_version": "chat-issue-ledger-v1", "observed_chats": chats, "history_rounds": len(history),
        "cases": {case: {"latest": latest[case], "issues": _top(totals[case], 10), "diagnostic_codes": _top(codes[case], 6),
                         "candidate_fact_gaps": _top(facts[case], 5), "examples": examples[case]} for case in sorted(latest)},
        "rule_trials": tested, "recent_rounds": rounds[-3:], "recent_rejections": rejections[-2:],
        "discovered_methods": _discovery_summary(discoveries, counterexamples), "recent_attempts": attempts[-2:],
        "archive_refs": archived_sources,
    }


def compact_issue_ledger(ledger):
    """逐题只给建议器最新退步、待解决的问题和一条诊断，缺失记录不算解决。"""
    cases = {}
    for case, row in ledger["cases"].items():
        latest = row["latest"]
        candidate, control = latest.get("candidate", {}), latest.get("control", {})
        regressions = latest.get("regressed_metrics", [])
        if candidate.get("trials") and candidate["full"] == candidate["trials"] >= control.get("trials", 0) and not regressions:
            continue
        current = latest.get("candidate_issues", {})
        ranked = [code for code in _COMPACT_PRIORITY if code in current]
        ranked.extend(code for code in current if code not in _COMPACT_PRIORITY)
        if not candidate or candidate["trials"] < control.get("trials", 0):
            ranked.insert(0, "CANDIDATE_RESULT_NOT_RECORDED")
        unresolved = {code: current.get(code, 1) for code in ranked[:2]}
        evidence = row["examples"]
        diagnostic = None
        for problem, kind in (("EVIDENCE_SCOPE_LOST", "scope_loss"), ("SEARCH_FILTERED_TO_ZERO", "search_filter")):
            if problem in current and kind in evidence:
                diagnostic = evidence[kind]
                break
        if diagnostic is None and "CLAIM_VALIDATION_REJECTED" in current:
            diagnostic = next((code for code in row["diagnostic_codes"] if code.startswith("CLAIM_")), None)
        if diagnostic is None and "MODEL_OR_EVALUATION_ERROR" in current:
            diagnostic = evidence.get("model_error")
        cases[case] = {"unresolved": unresolved, "diagnostic": diagnostic or next(iter(current), None)}
        if regressions:
            cases[case]["regression"] = {key: [control[key], candidate[key]] for key in regressions}
    return {"cases": cases}
