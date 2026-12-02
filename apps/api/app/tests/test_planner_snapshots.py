"""快照必须固定单次运行，且可在两种模型入口间复用。"""

import json

import pytest

from app.core.config import Settings
from app.modules.agent import service
from app.modules.agent.adaptive_planner import ADAPTIVE_PLANNER_SYSTEM_PROMPT, AdaptivePlannerService
from app.modules.agent.planner_snapshot import (
    PROMPT_MARKER, PlannerSnapshot, load_planner_snapshot, snapshot_digest, snapshot_path,
)
from app.modules.agent.repository import _safe_graph_state_snapshot
from app.modules.llm.schemas import UserIntentPlan


def save_snapshot(root, instruction):
    """用稳定假提示生成与真实登记相同的内容地址。"""
    snapshot = PlannerSnapshot(
        planner_schema_version="planner-decision-v1",
        base_prompt_ref=snapshot_digest(ADAPTIVE_PLANNER_SYSTEM_PROMPT),
        prompt_ref=snapshot_digest(ADAPTIVE_PLANNER_SYSTEM_PROMPT + PROMPT_MARKER + instruction),
        instruction=instruction, candidate_version="0001", candidate_batch_ref="1" * 64,
        holdout_experiment_ref="2" * 64, holdout_decision="INCONCLUSIVE",
    )
    path = snapshot_path(root, snapshot.snapshot_id)
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")
    return snapshot, path


class FakePlanner:
    """只记录真实发给客户端的提示，不访问外部模型。"""

    def __init__(self):
        self.prompts = []

    def complete_json(self, *, system_prompt, user_payload):
        self.prompts.append(system_prompt)
        return {"intent": "GENERAL_CHAT", "user_goal": "问候", "decision_type": "DIRECT_RESPONSE",
                "direct_response": "候选回复。"}


def test_pin_reuse_across_providers_and_config_rollback(tmp_path):
    """已开始的规划保持原快照，新模型可以加载同一个快照，清空 ID 可回退。"""
    first, _ = save_snapshot(tmp_path, "第一个策略说明。")
    second, _ = save_snapshot(tmp_path, "第二个策略说明。")
    config = Settings(database_url="postgresql://localhost/file_agent_evidence_test_unit", llm_enabled=True,
        llm_chat_model="compat-fake", adaptive_planner_mode="enabled", adaptive_planner_snapshot_dir=str(tmp_path),
        adaptive_planner_snapshot_id=first.snapshot_id)
    fake = FakePlanner()
    pinned = AdaptivePlannerService(settings=config, client=fake)
    new_config = config.model_copy(update={"adaptive_planner_snapshot_id": second.snapshot_id})
    newer = AdaptivePlannerService(settings=new_config, client=fake)
    codex = AdaptivePlannerService(settings=config.model_copy(update={"chat_llm_provider": "codex-login",
        "chat_codex_model": "codex-fake"}), client=fake)
    request = {"message": "你好", "attachments": [], "context_documents": [], "observation": None, "catalog_snapshot": {}}
    for planner in (pinned, newer, pinned, codex):
        planner.decide(**request)
    assert [snapshot_digest(p) for p in fake.prompts] == [first.prompt_ref, second.prompt_ref, first.prompt_ref, first.prompt_ref]
    assert pinned.snapshot_identity["snapshot_id"] == codex.snapshot_identity["snapshot_id"] == first.snapshot_id
    assert [p.snapshot_identity["model"] for p in (pinned, codex)] == ["compat-fake", "codex-fake"]
    rolled_back = AdaptivePlannerService(settings=config.model_copy(update={"adaptive_planner_snapshot_id": ""}), client=fake)
    rolled_back.decide(**request)
    assert fake.prompts[-1] == ADAPTIVE_PLANNER_SYSTEM_PROMPT and rolled_back.snapshot_identity is None


def test_shadow_keeps_legacy_answer_and_run_audit(tmp_path, monkeypatch):
    """选中快照后，普通聊天既沿用 Shadow 边界，也能追溯实际配置。"""
    snapshot, _ = save_snapshot(tmp_path, "空会话应澄清。")
    config = Settings(database_url="postgresql://localhost/file_agent_evidence_test_unit", llm_enabled=True,
        llm_chat_model="compat-fake", adaptive_planner_mode="shadow", adaptive_planner_snapshot_dir=str(tmp_path),
        adaptive_planner_snapshot_id=snapshot.snapshot_id, chat_document_summary_provider="disabled",
        agent_receipt_summary_provider="disabled")
    fake = FakePlanner()
    events = {}
    monkeypatch.setattr(service, "get_settings", lambda: config)
    monkeypatch.setattr(service, "log_event", lambda name, **fields: events.update({name: fields}))

    class Legacy:
        enabled = True

        def understand_user_request(self, **kwargs):
            return UserIntentPlan(intent="GENERAL_CHAT", user_goal="问候", decision_type="DIRECT_RESPONSE",
                                  direct_response="原方案回复。")

    runtime = service.AgentRuntimeService(llm_intent_service=Legacy(),
        adaptive_planner_service=AdaptivePlannerService(settings=config, client=fake))
    result = runtime.run_message("conversation", "user", "message", "你好")
    assert result.final_response == "原方案回复。"
    assert len(fake.prompts) == 1 and snapshot_digest(fake.prompts[0]) == snapshot.prompt_ref
    audit = events["agent.run.started"]["planner_snapshot"]
    assert audit["snapshot_id"] == snapshot.snapshot_id and audit["provider"] == "openai-compatible"
    state = _safe_graph_state_snapshot({"planner_snapshot": {**audit, "prompt": fake.prompts[0]}})
    assert state["planner_snapshot"] == audit


def test_changed_missing_and_incompatible_snapshots_fail_closed(tmp_path):
    """路径、内容和基础协议发生变化时，选中的策略不能悄悄切换。"""
    snapshot, path = save_snapshot(tmp_path, "候选说明。")
    with pytest.raises(RuntimeError, match="PLANNER_SNAPSHOT_INCOMPATIBLE"):
        snapshot.resolve_prompt("不同的基础提示", "planner-decision-v1")
    with pytest.raises(RuntimeError, match="PLANNER_SNAPSHOT_ID_INVALID"):
        load_planner_snapshot(tmp_path, "../x")
    state = json.loads(path.read_text())
    path.write_text(json.dumps({**state, "instruction": "内容被改了。"}))
    with pytest.raises(RuntimeError, match="PLANNER_SNAPSHOT_DIGEST_MISMATCH"):
        load_planner_snapshot(tmp_path, snapshot.snapshot_id)
    with pytest.raises(RuntimeError, match="PLANNER_SNAPSHOT_MISSING"):
        load_planner_snapshot(tmp_path, "c" * 64)
