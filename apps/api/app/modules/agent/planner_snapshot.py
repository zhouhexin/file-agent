"""不可变的规划提示词快照，模型连接由运行配置独立选择。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


PROMPT_MARKER = "\n\n[离线候选规划补充说明]\n"
_HASH_PATTERN = r"^[0-9a-f]{64}$"
_MAX_BYTES = 32768
Hash = Annotated[str, Field(pattern=_HASH_PATTERN)]


def snapshot_digest(value) -> str:
    """保持与 Harness 冻结提示词使用相同的散列编码。"""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class PlannerSnapshot(BaseModel):
    """快照只携带提示词数据和可核对的评估事实。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["planner-snapshot-v1"] = "planner-snapshot-v1"
    planner_schema_version: str = Field(min_length=1, max_length=80)
    base_prompt_ref: Hash
    prompt_ref: Hash
    instruction: str = Field(min_length=1, max_length=3000)
    candidate_version: str = Field(pattern=r"^[0-9]{4}$")
    candidate_batch_ref: Hash
    holdout_experiment_ref: Hash
    holdout_decision: Literal["IMPROVED", "NO_GAIN", "REGRESSION", "INCONCLUSIVE"]

    @property
    def snapshot_id(self) -> str:
        """完整内容决定快照 ID，同名文件无法替换成另一份指令。"""
        return snapshot_digest(self.model_dump(mode="json"))

    def resolve_prompt(self, base_prompt: str, schema_version: str) -> str:
        """在使用之前验证基础提示、完整提示和规划协议。"""
        if self.planner_schema_version != schema_version or self.base_prompt_ref != snapshot_digest(base_prompt):
            raise RuntimeError("PLANNER_SNAPSHOT_INCOMPATIBLE")
        prompt = base_prompt + PROMPT_MARKER + self.instruction
        if snapshot_digest(prompt) != self.prompt_ref:
            raise RuntimeError("PLANNER_SNAPSHOT_PROMPT_CHANGED")
        return prompt


def snapshot_path(directory: str | Path, snapshot_id: str) -> Path:
    """ID 只能是内容散列，运行时不会从消息或模型响应读取任意路径。"""
    if not re.fullmatch(_HASH_PATTERN, snapshot_id):
        raise RuntimeError("PLANNER_SNAPSHOT_ID_INVALID")
    return Path(directory).expanduser().resolve() / f"{snapshot_id}.json"


def load_planner_snapshot(directory: str | Path, snapshot_id: str) -> PlannerSnapshot:
    """拒绝无效文件，调用方可按 ID 重验或回退到此前版本。"""
    path = snapshot_path(directory, snapshot_id)

    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("DUPLICATE_SNAPSHOT_KEY")
        return value

    try:
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("PLANNER_SNAPSHOT_MISSING")
        with path.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise RuntimeError("PLANNER_SNAPSHOT_TOO_LARGE")
        snapshot = PlannerSnapshot.model_validate(json.loads(raw, object_pairs_hook=unique))
    except (ValueError, OSError, ValidationError):
        raise RuntimeError("PLANNER_SNAPSHOT_INVALID") from None
    if snapshot.snapshot_id != snapshot_id:
        raise RuntimeError("PLANNER_SNAPSHOT_DIGEST_MISMATCH")
    return snapshot
