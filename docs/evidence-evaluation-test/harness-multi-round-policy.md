# Harness 多轮回答策略入口

这一步先做开发集离线回放。操作者提供允许调整的范围、开发轨迹和评分标准。Harness 根据回放反馈自行选择怎样改，也可以选择不改。候选冻结为 JSON，每轮独立复算，并保留每次尝试。修改范围由宿主校验，评分由另一份固定规则决定。

可开放的选项涵盖最多尝试几轮、遇到什么结果可以提前结束、怎样选择已有证据回答，以及怎样处理已经解决的选文件提示。候选只能在操作者允许的选项内选择。回放最多走到原记录允许继续的位置，已经通过校验并且仍在当前授权范围内的答案才可回用。真正需要用户选文件时继续展示选择提示。权限、工具白名单、原文校验和操作确认由现有程序负责。

建议器只看到开发轨迹的状态、系统反馈和上轮回放表现。题干、文档、原文、人工预期和保留题留在评分侧。离线回放使用已发生的尝试，能检验提前停和选择结果的规则，无法预知改变规则后模型会产生的新回答。真实聊天验证和正式上线仍要单独进行。

## 操作者提供的三份文件

三个 JSON 放到 `runtime/evidence-test/datasets/` 下。以下用一条虚构开发记录展示格式，正式实验由你填写边界和评分标准。建议器不会收到 `rubric.json` 的具体预期值，能看到开发题在哪些字段上失配。

`boundary.json` 示例。`baseline` 是你要对照的原策略，`allowed` 逐项列出本次允许的值。`stop_on` 的每个内层列表是一组允许的提前停止条件，`[]` 表示仍按宿主原轨迹处理。

```json
{
  "schema_version": "multi-round-boundary-v1",
  "baseline": {
    "attempt_limit": 3, "stop_on": [],
    "answer_selection": "LATEST", "file_selection": "ANY_RECORDED"
  },
  "allowed": {
    "attempt_limit": [1, 2, 3], "stop_on": [[], ["COMPLETED"], ["COMPLETED", "PARTIAL"]],
    "answer_selection": ["LATEST", "LATEST_SUPPORTED", "COMPLETE_THEN_PARTIAL"],
    "file_selection": ["ANY_RECORDED", "UNRESOLVED_ONLY"]
  }
}
```

`development.json` 示例。按实际发生的先后写入每次工具尝试，只使用开发题。`has_validated_answer` 表示记录中确实有通过原文校验、仍适用于同一授权文件范围和版本的结论。需要切换文件范围或版本的轨迹另行分开记录。`scope_resolved` 表示该轮文件范围已经确定。`may_continue` 按原流程填写，最后一次为 `false`。

```json
{
  "schema_version": "multi-round-development-v1",
  "scope": "DEVELOPMENT_ONLY",
  "cases": [{"case_id": "D001", "attempts": [
    {"outcome": "PARTIAL", "may_continue": true, "has_validated_answer": true, "scope_resolved": true},
    {"outcome": "NO_EVIDENCE", "may_continue": false, "has_validated_answer": false, "scope_resolved": true}
  ]}]
}
```

可记录的结果为 `COMPLETED`、`PARTIAL`、`NO_EVIDENCE`、`NEEDS_FILE_SELECTION`、`FAILED`。如果服务发出了选文件提示但附件范围实际已经确定，仍记录 `NEEDS_FILE_SELECTION`，同时把 `scope_resolved` 记为 `true`。

`rubric.json` 示例。每条开发题可核对 `attempts_used`、`answer_at` 或 `needs_file_selection`。序号从 1 起算，`answer_at: null` 表示应当没有可展示的答案，省略字段表示该题不检查这一项。所选字段全部满足才算通过。

```json
{
  "schema_version": "multi-round-rubric-v1",
  "cases": [{"case_id": "D001", "answer_at": 1, "needs_file_selection": false}]
}
```

## 启动与复查

先在项目根目录运行预检。路径相对于独立测试目录，预检只读三份输入并返回基线分数。

```bash
python scripts/run_evidence_test.py harness multi-round-tune \
  --boundary datasets/multi-round-v1/boundary.json \
  --development datasets/multi-round-v1/development.json \
  --rubric datasets/multi-round-v1/rubric.json \
  --output experiments/harness-v1/multi-round-v1 \
  --max-requests 3
```

加 `--live` 后才会使用测试 `.env` 中的 Harness 模型设置调用建议器，每轮最多一次请求。候选越界或重复会记录拒绝；模型选择 `NO_CHANGE` 时停止。每轮保留候选原始提案、回放结果和模型调用账本，实验目录禁止覆盖。以下命令会校验文件散列并重新评分，全程零模型调用。

```bash
python scripts/run_evidence_test.py harness multi-round-compare \
  --experiment experiments/harness-v1/multi-round-v1
```

输出中的 `REPLAYED` 表示候选已在记录轨迹上回放。它不会调整前端聊天、启动业务 Tool、改源文件或自动上线。H011、H012 继续留在独立验收集。
