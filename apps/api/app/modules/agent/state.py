"""LangGraph Agent Runtime 的共享状态对象。

图状态必须显式定义，Planner 输出和 Tool 结果只能通过命名字段流转，
不能把任意 LLM 生成内容直接透传给 Tool。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict
from uuid import uuid4

from pydantic import BaseModel, Field


class AgentGraphState(TypedDict, total=False):
    """在 Agent Runtime 各节点之间传递的 LangGraph 状态。"""

    agent_run_id: str
    conversation_id: str
    user_id: str
    message_id: str
    message: str
    attachments: List[Dict[str, Any]]
    context_documents: List[Dict[str, Any]]
    catalog_snapshot: Dict[str, Any]
    planner_decision: Dict[str, Any]
    user_intent_plan: Dict[str, Any]
    planner_mode: str
    adaptive_planner_mode: str
    planner_schema_version: str
    planner_snapshot: Dict[str, str]
    shadow_planner_decision: Dict[str, Any]
    decision_type: str
    direct_response: Optional[str]
    clarification_question: Optional[str]
    planning_round: int
    tool_call_count: int
    executed_tool_signatures: List[str]
    # 仅独立实验宿主可安排同一证据步骤的一次补查。
    experiment_retry_signature: str | None
    experiment_retry_used: bool
    experiment_route: str | None
    experiment_route_used: bool
    experiment_review_used: bool
    selected_evidence_invocation_id: str
    last_dispatch_results: List[Dict[str, Any]]
    last_dispatch_tool_name: Optional[str]
    last_dispatch_step_id: Optional[str]
    observation: Dict[str, Any]
    search_attempts: List[Dict[str, Any]]
    effective_conditions: List[Dict[str, Any]]
    observed_document_ids: List[str]
    replan_requested: bool
    waiting_for_confirmation: bool
    current_step_index: int
    step_results: Dict[str, Dict[str, Any]]
    completed_step_ids: List[str]
    failed_step_ids: List[str]
    capability_suggestions: List[Dict[str, Any]]
    status: str
    intent: Optional[str]
    slots: Dict[str, Any]
    selected_skills: List[str]
    tool_plan: Dict[str, Any]
    tool_results: List[Dict[str, Any]]
    tool_invocations: List[Dict[str, Any]]
    result_summary: Dict[str, Any]
    document_results: List[Dict[str, Any]]
    async_job_ids: List[str]
    changeset_id: Optional[str]
    operation_plan_id: Optional[str]
    final_response: Optional[str]
    errors: List[str]


class ToolInvocationRecord(BaseModel):
    """一次 Tool 调用的内存态记录。

    后续数据库表会映射到这个结构；现在先保持结构化，可以避免 Tool 输出退化成不可审计的自由文本。
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    tool_name: str
    input_json: Dict[str, Any]
    output_json: Dict[str, Any]
    status: str
    changeset_id: Optional[str] = None
    operation_plan_id: Optional[str] = None
    placement_operation_id: Optional[str] = None


class AgentRunResult(BaseModel):
    """内存态 Agent Runtime 对外返回的运行结果。"""

    agent_run_id: str
    conversation_id: str
    user_id: str
    message_id: str
    intent: Optional[str]
    status: str
    selected_skills: List[str]
    tool_plan: Dict[str, Any]
    tool_results: List[Dict[str, Any]]
    tool_invocations: List[ToolInvocationRecord]
    # 实验只记录最终采用的工具调用，整条原始轨迹仍可独立复核。
    selected_evidence_invocation_id: str | None = None

    document_results: List[Dict[str, Any]] = Field(default_factory=list)
    search_context: Dict[str, Any] = Field(default_factory=dict)
    async_job_ids: List[str] = Field(default_factory=list)

    changeset_id: Optional[str] = None
    operation_plan_id: Optional[str] = None
    final_response: Optional[str] = None
    errors: List[str] = Field(default_factory=list)
