# 规划策略快照与回退

File Agent 先把已经验证过的规划候选存成一个不可变的提示词快照。配置选择快照，模型配置选择供应商和模型。一次 AgentRun 在开始时固定规划提示词，后续规划轮次使用同一份。运行审计保存快照 ID、提示词指纹和模型身份，便于回看当时用的版本。

这个做法参考了 Agnes Harness 的[不可变运行代际和会话绑定](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/docs/develop/state-ownership.md)及[显式迁移和历史保留](https://github.com/AgnesAI-Labs/agnes-harness/blob/main/docs/develop/architecture-plugins.md)。File Agent 的快照范围先限于规划提示词和验证出处，以单次运行作为绑定边界。切换通过现有环境配置及服务重启完成，下一轮对话可使用新配置。

快照登记入口从封存的 Harness 批次重建指定候选，从同一候选的完整保留题实验独立复算验证记录，再检查和当前程序的基础提示词、规划协议是否匹配。快照以内容散列命名并排他发布。同一份内容重复登记得到同一个 ID；文件缺失、内容变化或基础提示词不匹配时，选中该快照的 Adaptive 服务拒绝加载。

候选 `0001` 的参考记录是 32/32，其中 1 次超时后由旧规则答对，因此快照保留 `INCONCLUSIVE`。登记仅准备试运行材料。操作者可以用现有 `shadow` 配置观察实时规划，再显式切换到 `enabled`。历史快照保留，回退时选择之前的 ID 或清空 ID 回到内置提示词。后台只读检索续跑复用已经记录的工具参数。策略回退仅影响后续规划，已执行的文件业务仍由现有审计与撤销流程处理。

适合后续引入的是用带 revision 的发布记录协调多实例切换，以及在管理页展示配置选中的版本与实际使用的版本。跨整段会话固定版本、自动清理历史对象和独立插件运行代际，等到确实出现对应的运行需求再扩展。

## 登记、观察和回退

在项目根目录执行。若终端默认 Python 没安装项目依赖，请使用此前运行 Harness 的 `py311` Python。

```bash
python scripts/run_evidence_test.py harness planner-snapshot-stage \
  --batch experiments/harness-v1/contract-advisor-expanded-v1 \
  --version 0001 \
  --experiment experiments/harness-v1/independent-holdout-compare-v1
```

命令默认将 JSON 写入 `runtime/evidence-test/planner-snapshots/`，并返回 `snapshot_id`。重复登记会报告 `ALREADY_STAGED`。下列命令验证已有对象，也会显示当前配置是否选择了它。

```bash
python scripts/run_evidence_test.py harness planner-snapshot-show --id <snapshot_id>
```

准备观察时，把以下内容写入独立测试 `.env`，再通过测试启动器重启 API 和分析 worker。

```dotenv
ADAPTIVE_PLANNER_SNAPSHOT_DIR=./planner-snapshots
ADAPTIVE_PLANNER_SNAPSHOT_ID=<snapshot_id>
ADAPTIVE_PLANNER_MODE=shadow
ADAPTIVE_PLANNER_SHADOW_SAMPLE_PERCENT=100
```

`agent.run.started` 日志和受控 AgentRun 状态保存 `planner_snapshot`，含快照 ID、完整提示词指纹、配置的模型供应商和模型名。该信息表示本轮配置的策略；是否实际调用模型仍以规划记录为准。Shadow 会增加模型调用。待完成检索和最终回答验证后，如果要让候选实际接管测试流量，可设 `ADAPTIVE_PLANNER_MODE=enabled` 并显式设置 `ADAPTIVE_PLANNER_ROLLOUT_PERCENT`。要直接恢复原来的聊天路线，把模式切回 `legacy`。要回退到内置 Adaptive 提示词，可保留 Adaptive 模式并清空 `ADAPTIVE_PLANNER_SNAPSHOT_ID`。

Codex 登录和 OpenAI-compatible API 沿用 `CHAT_LLM_PROVIDER` 及原有模型配置。换模型时保留同一个快照 ID。在新模型上对照原方案和候选可以验证新模型的适用性。部署到其他机器时，把已登记的 JSON 一起分发到配置的快照目录，并保留文件名中的内容散列。
