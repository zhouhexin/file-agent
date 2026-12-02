# 优化范围与验收要求衔接：第一步

日期：2026-11-24。

## 目标

保留完整题库、Gold及原严格判定，先让宿主明确说明：提示词实际能够影响哪些任务，哪些由固定程序提前决定，以及当前优化是否可能达到严格验收要求。第一步不开放模型修改生产代码或固定分支，也不处理提案9条引用的自动修正。

## 最小实现

新增独立范围审计模块，放在旧improvement评分实现之外。输入只能来自现有独立比较器已核验的C来源、开发题及开发反馈。按源反馈逐题分类：全部观察均为PREFLIGHT且标记OUTSIDE_PROMPT_POLICY，才确认为固定分支；出现ADAPTIVE则记录提示参与；混合或没有足够观察记录为待核验。失败、超时和回退不能单凭结果被划出提示研究分母。

新增 `harness optimization-scope --source ... [--output ...]`，默认只读核验并输出，不调用模型；指定新输出目录时保存范围JSON、开发反馈契约及中文说明。冻结身份包含开发输入、Gold和来源完整性散列。报告不包含保留题、正文和预期答案。

报告保留：总题数、提示参与题、固定分支题及待核验题、固定分支实际对错、原全量验收记录和机器可读阻塞原因。提示范围仅为研究说明，不能生成IMPROVED、正式推荐或替代原评分。

在当前用户使用的CLI启动入口campaign-run、campaign-loop和adaptive-iterate接入相同范围检查。默认检查可返回SCOPE_BLOCKED及model_calls=0，而不是误导性的CHECK_PASSED；live在创建实验目录及模型请求前拒绝已确认固定分支或混合范围阻塞。该守卫是CLI的实验启动检查；不改变底层历史重放、评分函数或直接Python研究调用的协议。

范围说明不交给模型当作删题授权，不提供忽略阻塞的命令开关。待核验记录明确列出，不假称已证明无法优化；固定或混合范围需先解决宿主策略与验收协议衔接，之后再启动新循环。

## 历史兼容

不修改旧improvement源码及trusted_code_ref计算、不改原候选提示、分母、source输入和封存文件。新模块不放入旧可信执行器散列目录；CLI新增预检查不属于候选可改位置。旧compare输出和严格门槛不变。旧C固定候选测量仍可运行，用于如实记录宿主行为；此次不启动真实模型。

## 验收

Fake覆盖：固定错误和固定正确都明确不可由提示影响；一次失败或回退不会被归为固定分支；混合观察和缺失观察明确待核验；未知题引用、缺少预定两组反馈、篡改等拒绝或不作固定认定；完整题数和固定失败不被隐藏；不输出虚假的研究通过。

CLI覆盖默认零调用、live阻塞发生在runner之前且无新实验、无阻塞时原流程继续。使用已核验真实C来源零调用生成报告，预期23题、R035固定，其余题不因失败被剔除。跑相关既有CLI与自主循环回归，旧封存目录字节清单保持不变。

## 用户怎样使用

```bash
python scripts/run_evidence_test.py harness optimization-scope \
  --source experiments/harness-v1/adaptive-validation-expanded-v4 \
  --output experiments/harness-v1/optimization-scope-expanded-v4
```

看到SCOPE_BLOCKED不是候选失败或网络错误，而是这组题包含当前候选改不到的验收阻塞。第一步完成后只能明确、安全地阻止无望的全量严格优化；要使R035可优化，需要后续单独开放受控流程策略并保持完整业务验收，不能宣称本步骤已经让R035问题自动解决。

## 开发与验收结果

已新增 `app/modules/evidence_harness/optimization_scope.py` 和 `app/tests/test_optimization_scope.py`；修改可信宿主CLI接线，新增optimization-scope并为三个提示优化入口增加范围守卫。未修改旧评分器、候选提示、固定预检或可信执行器散列；README、runbook及操作文档已同步。

最新代码的专项与CLI选择回归为27通过、65未选：包括21项范围测试及原CLI用例，覆盖三入口默认/live阻塞、合法范围继续进入原runner、真实输出目录边界和源C重验。首次较大回归发现live重复Provider检查，已改为live先检查源范围，由原runner检查Provider一次，原失败用例已通过。修复前启动的较大旧套件因历史重放耗时而停止，不记作全套回归通过。

真实零调用审计已生成 `experiments/harness-v1/optimization-scope-expanded-v4/`：23题保留、22题提示参与、R035为固定分支、无待核验题。R035两组各3次INCORRECT观察均保留；源开发结果原版1/69、旧候选21/69未改变。用原自动循环检查命令得到SCOPE_BLOCKED、model_calls=0、launch_allowed=false，没有创建新的优化实验。

旧27题C实验1689个封存文件、自主循环4603个封存文件的内容散列均与原清单一致。`git diff --check`通过。本次没有发起真实模型请求，不自动续跑。
