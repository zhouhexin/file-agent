# 将明确契约问题交给建议器：本轮执行说明

日期：2026-11-24。用户要求由建议器依据已确认问题提出修改，不人工代写业务修复规则。

## 本轮做什么

复用现有repair-freeze协议，不新增业务修改入口。来源使用auto-loop-expanded-v4第1循环已完成的开发复测；参考保留新27题C实验中的旧候选。两者都绑定同一份23题开发输入。只读核验后，从该复测的真实调用和逐题规划结果生成私有诊断文件，不放入保留题、Gold、答案参考或凭证。

已确认问题包括：模型声明正文任务却使用应用无法映射的意图；检索主题短语超过真实schema的30字符限制。具体参数错误仍由现有parameter_diagnostics复验，不人工拼接错误计数。意图清单由application_intent_contract取得，工具约束由实际Tool schema取得。

建议器同时看到完整开发反馈、已有历史、旧参考说明和宿主提供的机械契约配方。模型自主决定POLICY_TEXT、INTENT_CONTRACT、TOOL_CONTRACT、BOTH_CONTRACTS或NO_CHANGE；不强制其选某种修复。若选择契约配方，宿主只附带真实名称和阈值，不替模型编写策略。

R035的PREFLIGHT/OUTSIDE_PROMPT_POLICY继续保留在开发反馈中；生成候选不等于解决了这个固定分支阻塞。repair-freeze只请求建议、生成受限补丁及模拟，不运行真实规划对照，因而不是绕过SCOPE_BLOCKED重启全量优化。

## 预算和边界

最多生成1版、最多1次建议器调用、活动预算900秒。失败或格式拒绝如实记录，不自动补发请求。只有原提示常量的隔离候选可以变化；执行代码、评分、Gold、固定预检、模型配置和生产策略不改。

先零调用检查，再执行同参数live。live仅授权候选生成与固定模拟，业务效果保持NOT_EVALUATED。模拟不调用真实规划模型。旧参考及生产策略不自动替换。候选是否能改善R001，需要后续另行对照验证。

## 本轮路径与命令

私有诊断：`runtime/evidence-test/datasets/validation-expansion-v4/contract-advisor-diagnostics-v1.json`。

```bash
python scripts/run_evidence_test.py harness repair-freeze \
  --source experiments/harness-v1/auto-loop-expanded-v4/cycles/0001/retest \
  --reference experiments/harness-v1/adaptive-validation-expanded-v4 \
  --diagnostics datasets/validation-expansion-v4/contract-advisor-diagnostics-v1.json \
  --output experiments/harness-v1/contract-advisor-expanded-v1 \
  --max-versions 1 --max-requests 1 --max-active-seconds 900
```

datasets和experiments参数均相对于子进程工作目录runtime/evidence-test；diagnostics也可以传项目内该文件的绝对路径。检查通过后同参数加live，仅执行一次。已有输出目录不覆盖、不恢复。

## 完成标准

保留建议器实际输入身份、原始提案、输出校验、补丁及模拟结果、调用用量和失败记录。明确区分“模型已经提出”“补丁通过安全/模拟校验”和“真实业务改善”，不能把前两项当成最后一项。

## 本次实际结果

已完成零调用检查及一次真实建议请求。最终为COMPLETED / VERSIONS_FROZEN，版本0001为FROZEN、testable=true。共1次建议器调用，无失败，已知输入78,995 Token、输出591 Token；模拟没有调用真实规划模型。

模型自主选择BOTH_CONTRACTS，提出以下通用修改：

1. 内容提取、回答、比较和引用任务使用应用实际支持的内容意图；只找文件时使用文件检索意图。发现文件后仍保留原始内容目标。
2. 检索主题短语不超过真实字段上限30字符，完整来源条件保留在查询中，不靠截断来源或改变范围满足限制。
3. 初次不请求展示全部结果；只有后端已完成真实澄清并提供可引用选择时，才按该选择使用该能力，不编造标识。

策略文字来自原始proposal.json。宿主根据其BOTH_CONTRACTS选择，机械附带真实意图名称清单和工具约束数据，生成受限candidate.patch。主程序、意图映射函数、固定预检、原题和Gold没有修改。

编译、固定模拟回归和契约检查均通过，包括长短语仍被拒绝、未解决的展示全部请求仍被拒绝、正常检索输入可接受和所附意图名称可识别。business_effectiveness=NOT_EVALUATED；没有发起真实规划复测，不代表R001效果已改善。

候选及调用记录位于 `runtime/evidence-test/experiments/harness-v1/contract-advisor-expanded-v1/`，原始建议在 `versions/0001/proposal.json`，补丁在同目录candidate.patch，模拟在simulation.json，最终状态在根comparison.json。

R035范围阻塞仍然存在。testable=true表示该版本可被独立测量，不表示全量自主优化门槛已解除；没有自动选优、留用、替换参考或上线。后续若测量此候选，需要另行启动独立对照并保留R035的完整结果。

## 下一步：独立测量固定候选0001

这次对照是“旧参考方案”与“新候选0001”，不再调用建议器，不改变候选。23道开发题全部保留，两组各重复2次，共92个计划试次；考虑失败及回退，每试次最多3次调用，调用上限276。原4道保留题不参加本轮。

先零调用检查：

```bash
python scripts/run_evidence_test.py harness repair-test \
  --batch experiments/harness-v1/contract-advisor-expanded-v1 \
  --version 0001 \
  --output experiments/harness-v1/contract-advisor-expanded-v1-test-0001 \
  --repetitions 2 \
  --max-requests 276 \
  --max-active-seconds 7200
```

检查通过后，在相同命令末尾加 `--live` 才开始真实模型测量。结束后：

```bash
python scripts/run_evidence_test.py harness repair-compare \
  --experiment experiments/harness-v1/contract-advisor-expanded-v1-test-0001
```

重点查看R001参数错误和意图识别是否减少、正文任务和文件列表任务的逐题结果，以及重复稳定性。R035继续如实报告为固定分支，不能删除它抬高分数；固定候选独立测量不等于解除全量自主优化的范围阻塞，真实改善与严格验收仍须分别说明。

输出目录已存在时应先核对原任务状态，不覆盖或自动重跑。活动预算7200秒不保证整个进程两小时内退出，最终只读核验另计。本轮测量不自动留用、替换旧参考或修改生产程序。

启动准备核对当时返回CHECK_PASSED、case_count=23、版本0001为FROZEN且testable=true、调用上界276、model_calls=0。用户随后已经完成真实对照，不要重复使用同一输出目录启动。

## 独立真实测量已完成

repair-compare只读独立重算与封存结果一致：两组各46个试次齐全，旧参考20/46、新候选40/46；候选两遍均20/23，有19题两遍都正确。严格质量判定仍REGRESSION，剩余R001两次35字符超限、R035两次固定预检、R002一次超时回退及R015一次澄清。

本轮92次规划相关模型调用，建议器调用0，记录活跃耗时约22分16秒。未使用保留题，未自动留用或更新生产策略。详细分析见[候选0001真实对照结果](harness-contract-candidate-v1-test-analysis.md)。
