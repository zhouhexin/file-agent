"""可信宿主的优化范围审计：保留完整业务分母，阻止不可达的提示词优化验收。"""

from collections import Counter

from app.modules.evidence_evaluation.frozen_inputs import digest, write_new_json
from app.modules.evidence_harness.optimizer import _directory
from app.modules.evidence_harness.improvement import adaptive_iteration as iteration


def assess(origin):
    """仅接受已核验开发来源；缺失、回退和混合观察不冒充已确认的固定分支。"""
    cases = origin["cases"]
    refs = {digest(c.case_id): c.case_id for c in cases}
    packet = origin["feedback"]
    if packet.get("split") != "DEVELOPMENT" or packet.get("holdout_usage") != "NOT_READ_BY_ADVISOR":
        raise ValueError("OPTIMIZATION_SCOPE_DEVELOPMENT_REQUIRED")
    repetitions = origin["metadata"]["authorization"]["repetitions"]
    if type(repetitions) is not int or repetitions < 1:
        raise ValueError("OPTIMIZATION_SCOPE_REPETITIONS_INVALID")
    slots = {}
    for item in packet["items"]:
        ref, arm, n = item["case_ref"], item["arm"], item["repetition"]
        if ref not in refs or arm not in {"control", "candidate"} or type(n) is not int or not 1 <= n <= repetitions:
            raise ValueError("OPTIMIZATION_SCOPE_OBSERVATION_INVALID")
        key = ref, arm, n
        if key in slots:
            raise ValueError("OPTIMIZATION_SCOPE_DUPLICATE_OBSERVATION")
        slots[key] = item
    rows = []
    for ref, cid in refs.items():
        observed = [v for (r, _, _), v in slots.items() if r == ref]
        complete = len(observed) == 2 * repetitions
        modes = {i.get("effective_mode") for i in observed}
        fixed = complete and modes == {"PREFLIGHT"} and all(
            i.get("optimization_scope") == "OUTSIDE_PROMPT_POLICY" for i in observed)
        if fixed:
            category = "FIXED_HOST_BRANCH"
        elif complete and "PREFLIGHT" not in modes and "ADAPTIVE" in modes:
            category = "PROMPT_REACHED"
        else:
            category = "UNVERIFIED_OR_MIXED"
        rows.append({"case_id": cid, "scope": category, "complete_observation": complete,
                     "planned_observations": 2 * repetitions, "recorded_observations": len(observed),
                     "source_outcomes": dict(Counter(i.get("task_outcome", "UNKNOWN") for i in observed))})
    fixed_ids = [r["case_id"] for r in rows if r["scope"] == "FIXED_HOST_BRANCH"]
    unknown_ids = [r["case_id"] for r in rows if r["scope"] == "UNVERIFIED_OR_MIXED"]
    blocked = bool(fixed_ids or unknown_ids)
    return {"schema_version": "optimization-scope-v1", "stage": "SCOPE_BLOCKED" if blocked else "SCOPE_ALIGNED",
            "optimization_kind": "PROMPT_APPENDIX_ONLY", "model_calls": 0,
            "source_ref": origin["source_ref"], "development_inputs_ref": digest(origin["inputs"]),
            "development_gold_ref": digest(origin["gold"]), "case_count": len(cases), "cases": rows,
            "fixed_host_case_ids": fixed_ids, "unverified_case_ids": unknown_ids,
            "prompt_reached_case_count": sum(r["scope"] == "PROMPT_REACHED" for r in rows),
            "blocking_codes": (["FIXED_BRANCH_OUTSIDE_PROMPT_SCOPE"] if fixed_ids else []) +
                              (["OPTIMIZATION_SCOPE_NOT_VERIFIED"] if unknown_ids else []),
            "full_task_acceptance": {"policy": "UNCHANGED_ALL_DEVELOPMENT_CASES",
                                     "case_count": len(cases), "source_development_results": origin["history"][0]["arms"]},
            "research_scope": {"acceptance_passed": False, "selection_authorized": False,
                               "note": "范围划分只解释研究边界，不能删除题目、改变旧分数或代替完整验收。"},
            "launch_allowed": not blocked, "holdout_included": False, "automatically_adopted": False}


def for_checked(checked):
    """始终重验原C开发投影；不根据候选或半份新历史的失败事后缩减范围。"""
    return assess(iteration.load_source(checked["directory"]))


def for_source(source, history=()):
    """live先核对源范围，Provider检查仍由原runner执行一次，避免重复构建建议载荷。"""
    from app.modules.evidence_harness.improvement import campaign
    directory, _ = campaign.resolve_source(source, history)
    return for_checked({"directory": directory})


def audit(source, output=None):
    """默认只读；显式输出另建审计目录，不写入封存实验或运行模型。"""
    origin = iteration.load_source(source)
    report = assess(origin)
    if output is not None:
        output = _directory(output)
        source_dir = origin["directory"].resolve()
        if output.resolve().is_relative_to(source_dir):
            raise ValueError("OPTIMIZATION_SCOPE_OUTPUT_INSIDE_SOURCE")
        output.mkdir(parents=True, mode=0o700, exist_ok=False)
        write_new_json(output / "scope.json", report)
        write_new_json(output / "integrity.json", {"scope_ref": digest(report)})
        lines = ["# 提示词优化范围检查", "", f"状态：{report['stage']}。开发题共{report['case_count']}道，未读取保留题给建议器。",
                 "所有题和原失败都继续参加完整业务验收。此报告不生成合格候选，不改旧分数。", "",
                 "| 题号 | 范围 | 源观察结果 |", "|---|---|---|"]
        lines += [f"| {r['case_id']} | {r['scope']} | {r['source_outcomes']} |" for r in report["cases"]]
        lines += ["", "FIXED_HOST_BRANCH：固定程序提前决定，提示词未参与。",
                  "PROMPT_REACHED：观察到提示参与，不代表已答对或所有调用都有效。",
                  "UNVERIFIED_OR_MIXED：资料不足或路径混合，不能当成固定分支剔除。", "",
                  "有固定或未核验范围阻塞时，不启动新的全量严格提示优化循环；需先衔接受控策略范围和验收。"]
        (output / "范围说明.md").write_text("\n".join(lines) + "\n")
    return report
