# 冻结保留题的隔离对照

把已冻结的保留题交给同一台规划模型。两组使用候选冻结时的源码和相同工具目录，一组加载当时的旧参考，另一组加载指定候选版本。每轮交替两组先后，每次只测首轮规划，评分同时核对预期路线与决策类型。

入口重建已封存的候选，校验题集与人工标签散列，拒绝与候选开发集重复的题干、运行、文件 ID 或文件族。原有 4 道保留题保留来源并单列，新增 12 道也单列。建议器不会参与。答案原文、人工标签和旧试次结果留在评分侧。

计划试次、调用上限、停止原因、失败和基础设施回退均可核对。真实运行需要 `--live`，默认只检查输入、模型身份和预算。结束后可从记录独立重算，不依据缓存的分数。首轮规划比较结束后可以单独开展检索范围与最终答案的验收。

从项目根目录先预检。命令读取 `runtime/evidence-test/.env` 中的 Harness 模型配置。

```bash
python scripts/run_evidence_test.py harness holdout-test \
  --batch experiments/harness-v1/contract-advisor-expanded-v1 \
  --version 0001 \
  --dataset datasets/independent-holdout-v1/frozen-holdout-v1/cases-v1.json \
  --output experiments/harness-v1/independent-holdout-compare-v1 \
  --repetitions 2 --max-requests 192 --max-active-seconds 7200
```

出现 `CHECK_PASSED` 后，同一条命令加 `--live` 才会实际调用模型，并生成新的实验目录。16 题 × 2 组 × 2 次等于 64 个计划试次。单个试次最多请求三次，因此总上限是 192 次，实际调用量按账本计算。模型供应商变化需要使用已有的模型配置授权。Codex 同时记录它是否支持强制输出 token 上限。

结束后用以下命令查看重新核算的分数。若需另开一次实验，给 `--output` 换一个新目录。

```bash
python scripts/run_evidence_test.py harness holdout-compare \
  --experiment experiments/harness-v1/independent-holdout-compare-v1
```

报告的 `cohorts` 分别列出 `EXISTING_HOLDOUT` 和 `NEW_HOLDOUT`，也保留每题的路线、决策类型、用量和耗时。`INCONCLUSIVE` 表示尚不足以确认改善，例如预算停止或部分题触发固定预检和降级。现有冻结记录里的原保留题曾参与较早的验证，新增 12 道题的单列成绩更适合衡量这次扩充的覆盖范围。

历史只读重放兼容已核验的聊天 Codex 改动前后源码身份。真实对照从候选原来的基线快照复制两组，执行前仍须通过沙箱和保护项检查。
