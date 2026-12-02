# 优化范围检查怎样使用

这一步先检查“候选能改的地方”和“验收要求”能否对上，不消耗模型额度、不改配置、不重启服务。

在项目根目录、原Python环境执行：

```bash
python scripts/run_evidence_test.py harness optimization-scope \
  --source experiments/harness-v1/adaptive-validation-expanded-v4 \
  --output experiments/harness-v1/optimization-scope-expanded-v4
```

命令使用独立测试env。source应是已完成、可独立核验的C实验目录；不是题库JSON，也不直接传auto-loop根目录。省略output只在屏幕输出，指定output须是新的实验目录；已有报告不覆盖，不能往原封存实验里加文件。

报告包括scope.json、integrity.json、范围说明.md。报告保留所有开发题及源结果，原4道保留题不会进入反馈。scope.json包含开发输入、Gold及来源完整性散列，不输出人工答案或保留标签。单独的完整性散列便于追溯，报告不是可导入替代Gold或正式候选锁。

| 状态或范围 | 大白话 |
|---|---|
| SCOPE_ALIGNED | 没发现已确认的范围阻塞；不代表候选通过，仍须执行原严格测试 |
| SCOPE_BLOCKED | 存在固定或尚未核验的范围，当前不启动全量严格提示优化 |
| FIXED_HOST_BRANCH | 源两组完整观察都由程序预先处理，没有执行候选提示 |
| PROMPT_REACHED | 源观察中提示参与过；错误、超时或回退仍保留，不算自动通过 |
| UNVERIFIED_OR_MIXED | 观察缺失、路径混合或证据不足，需要核验；不能偷偷删掉 |

完整业务结果见full_task_acceptance，题数保持23；提示研究边界见research_scope。研究范围只作说明，acceptance_passed和selection_authorized始终为false，不能据此宣称某方案已提高或通过。

本轮预期R035为固定分支，其余22题有提示参与。R035失败继续保留；不会把23题改成22题来运行，也不会改旧实验REGRESSION或NO_ELIGIBLE_CANDIDATE。

campaign-run、campaign-loop（含reference模式）和adaptive-iterate的CLI默认检查已接入这项判断。存在阻塞时返回SCOPE_BLOCKED、model_calls=0、blocking_codes和题号；加live也不会启动runner、创建新优化实验或请求模型。不提供忽略阻塞的开关。底层Python研究接口和历史compare按原协议保留，该守卫不替代原权限、预算或隔离校验。

看到阻塞后不要直接重跑大循环。下一步需要单独明确怎样开放受控流程策略，或怎样正式定义提示研究与完整业务验收的关系。修改固定分支需要新方案和新验证，不能仅把报告中的FIXED_HOST_BRANCH改成PROMPT_REACHED。

本次不包含提案引用超限的自纠正，也不修复意图映射；这两项仍是后续工作。开发边界和验收见[方案](harness-optimization-scope-plan.md)。
