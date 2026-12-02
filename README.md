# File Agent

Harness 可用 `chat-e2e-run` 跑真实聊天对照，再用 `chat-e2e-improve` 基于最终回执提出候选并复测。[端到端验收](docs/evidence-evaluation-test/harness-chat-end-to-end.md)

独立测试库的聊天与在线 Shadow 评估可统一走 Codex 登录，共用 `CHAT_CODEX_MODEL`。[测试配置](docs/evidence-evaluation-test/standalone.md)
普通证据问答可开启逐项证据审计，并在聊天中显示已确认缺失的要点。[逐项证据验收](docs/evidence-evaluation-test/evidence-requirement-reporting.md)
独立测试环境可用 `chat-e2e-evolve` 自动生成运行条件、进行真实聊天对照并迭代。可用 `--max-advisor-requests` 给提案修正留出请求次数，用 `--compact-feedback` 精简建议器收到的逐题反馈。[Harness 自主实验](docs/evidence-evaluation-test/harness-autonomous-runtime-evolution.md)

`chat-e2e-replay-failure` 可在只读测试库给两组注入同一首轮规划故障，检查检索结果在哪一步被筛掉。该命令零模型调用。[同一故障回放](docs/evidence-evaluation-test/harness-next-evolution-plan.md#首次同一故障回放)

`chat-e2e-replay-improve` 读取同一故障报告，显式加 `--live` 时让建议器选一项补搜改法并自动回放两题。[测试命令](docs/evidence-evaluation-test/harness-next-evolution-plan.md#让-harness-读回放并提一个新方案)

Harness 多轮回答策略可用 `multi-round-tune` 在操作者给出的边界内生成候选并回放开发轨迹，`multi-round-compare` 可独立复算。默认只预检。[输入格式和命令](docs/evidence-evaluation-test/harness-multi-round-policy.md)

Harness逐版建议现支持绑定已完成开发复测的v2诊断引用，自动重建最新反馈、已测候选和参数实际长度，再交建议器提出新版本；新批次为v3，旧v1/v2按原协议重放。本轮一次建议及停止条件见[有限改进执行说明](docs/evidence-evaluation-test/harness-contract-final-attempt-plan.md)。

Harness优化范围检查：自主提示优化的CLI会先检查开发题是否包含候选无法影响的固定分支；阻塞时返回 `SCOPE_BLOCKED`，即使加live也不启动付费循环。旧题、Gold和严格评分不变。零调用审计命令见[优化范围与验收衔接](docs/evidence-evaluation-test/harness-optimization-scope-usage.md)。

Harness 自修复逐版测试：`repair-freeze` 诊断并冻结受限补丁、运行模拟；`repair-test --version ...` 或显式 `--all` 对照每个安全版本。无选优、无自动留用，旧参考不变。默认零调用，完整命令见[逐版本操作文档](docs/evidence-evaluation-test/harness-frozen-repair-versions-usage.md)。

冻结生成 v2 将单次连接失败记为该版本 GENERATION_FAILED，并在原预算内继续下一版；部分成功显示 PARTIAL_VERSIONS_FROZEN。已知旧批次的冻结版本保持只读可测，不需重生成。

Harness 保留旧方案的改进入口：`campaign-loop --reference <旧实验目录>`，先在当前环境重新对照旧方案，再主要从保留说明做小范围修改；未通过重复对照时保留旧方案。默认零调用，使用步骤见[参考方案模式](docs/evidence-evaluation-test/harness-reference-candidate-usage.md)。

Windows 的 Harness 自动改进测试直接使用现有本机 Python：`.\scripts\run_harness_windows.ps1 -Action Check -Python <python.exe>` 检查环境，`-Action Acceptance` 运行本地假模型验收，不需要 Docker 或 Build。候选只允许受限 AST 修改，采用 Python 审计与 Windows Job；这不是任意代码的系统沙箱。完整步骤见 [Windows 本地 Python 测试](docs/evidence-evaluation-test/harness-windows-local-python-plan.md)。

Harness自动循环入口：`campaign-loop`在一份总预算内串起探索、固定复测和反馈再探索；默认只检查，显式live执行。候选仍由模型提出，阶段分别冻结封存，正式入选标准及保留集边界不变。运行及记录说明见[自动循环步骤](docs/evidence-evaluation-test/harness-auto-loop-usage.md)。

Harness测试代理修复：独立测试env可用`EVIDENCE_HARNESS_PROXY_URL`固定网络通路，仅harness启动器映射到子进程代理，正式服务不变；37项测试及一次真实固定假问题探测通过。继续测试使用[新v4步骤](docs/evidence-evaluation-test/harness-proxy-fix.md)。

面向学校/学工业务场景的对话式文件工作智能体。

File Agent 不是传统网盘，也不是只会问答的知识库系统。用户通过聊天框上传、读取、OCR、分类、检索、整理和处理文件；系统使用 LangGraph 驱动 Agent Runtime，通过白名单 Tool 执行文件处理，并用 ChangeSet、OperationPlan 和证据链保证每次操作可追溯、可确认、可审计。

## 文档

- [证据评估器 MVP](docs/2026-10-28-evidence-evaluator-mvp.md)：证据包建立后旁观检查缺信息、同口径矛盾与旧内容版本；默认关闭，附文件清单、开启与评测方法。
- [评估失败诊断](docs/2026-10-29-evidence-evaluation-error-diagnostics.md)：区分网络、额度、超时和格式问题，记录安全的调用阶段、异常类型、HTTP状态与中文说明。
- [模型返回形态记录](docs/2026-10-30-model-response-shape-diagnostics.md)：定位空content、返回类型、JSON顶层和长度结束原因，仅记录结构与计数。
- [大白话日志阅读说明](docs/evidence-evaluation-test/log-reading-guide.md)：用真实一次请求解释COMPLETED、MISSING、PARTIAL与NEEDS_REVIEW为何可以同时出现。
- [60条人工测试集方案](docs/evidence-evaluation-test/manual-60-plan.md)及[Excel空白模板](docs/evidence-evaluation-test/manual-60-template.xlsx)：四组各15条选材任务、易误判反例、三轮记录、P/R/F1与Token/延迟统计；真实金标尚待填写。
- [固定真实输入与独立评测](docs/evidence-evaluation-test/frozen-real-input-usage.md)：按指定题目/文档采集实际证据包，绑定人工标签，绕过规划与检索重复评估；默认关闭采集，不改变原答案。
- [输出额度单变量对照步骤](docs/evidence-evaluation-test/output-budget-comparison-steps.md)：独立6000 Token配置；先检查，再显式运行三题三轮live，保留原3000 Token基线。
- [反馈驱动Harness最小闭环方案](docs/evidence-evaluation-test/feedback-driven-harness-mvp-plan.md)：[反馈整理](docs/evidence-evaluation-test/harness-step1-acceptance.md)、[LLM建议](docs/evidence-evaluation-test/harness-step2-acceptance.md)、[受控复测/独立比较](docs/evidence-evaluation-test/harness-step3-acceptance.md)及[完整离线流程/历史反馈](docs/evidence-evaluation-test/harness-step4-acceptance.md)已实现。`harness cycle`默认只检查，显式`--live`才运行一个候选，含建议最多19次/1800秒；`--previous-cycle`开始新一轮并继承历史，`inspect-cycle`只读查看。307项相关测试通过，不自动采纳或改变Shadow。
- [首轮路由Harness最小方案与操作](docs/evidence-evaluation-test/routing-harness-minimal-plan.md)已实现。`routing-prepare`只读导出真实任务、`routing-freeze`绑定人工路由标签、`routing-cycle`调用同版LangGraph规划节点进行候选对照，默认只检查，显式`--live`调用模型。`routing-compare`独立检查首轮路由及计划范围，检索和答案质量标记为未执行。

  路由建议器可通过`--advisor-max-output-tokens 8000`单独设置输出额度，允许3000/6000/8000、默认3000。默认检查展示实际额度，规划请求上限为3000。复测及旧记录兼容说明见[独立额度操作](docs/evidence-evaluation-test/routing-harness-minimal-plan.md#11-独立建议器额度与本次复测)。
- [Harness自主补丁四阶段操作](docs/evidence-evaluation-test/harness-self-improvement-usage.md)：机器反馈、LLM生成受限判断条件、macOS隔离试跑、独立验收及有限多轮迭代。`self-cycle`默认只检查，显式`--live`才调用模型；仅改变实验副本，不自动上线。首版限legacy首轮路由，开发验收使用Fake。

  [Adaptive评测A阶段操作](docs/evidence-evaluation-test/harness-adaptive-stage-a-usage.md)已接通：`planning-evaluate --planner-mode enabled`默认零模型调用检查，追加`--live`建立独立原版基线；`planning-compare`只读重放并区分Adaptive、legacy回退和规则。A入口只评测规划原版，不改线上模式；策略修改另见B阶段，实际检索/回答评测尚未接入。

  [Adaptive策略B阶段操作](docs/evidence-evaluation-test/harness-adaptive-stage-b-usage.md)新增`adaptive-cycle`：依据核验后的A失败，让建议模型自主生成一段通用规划补充说明，只追加到隔离副本，再对照原版；`adaptive-compare`独立重放验收。默认检查零调用，显式live才运行，一个候选、两题最多13次请求，保留NO_CHANGE，不自动上线。

  首次真实B结果为NO_GAIN（两组各1/2）。机器反馈现已分开最终目标、当前工具动作和应用意图契约，明确schema通过不等于intent可识别；新候选使用`adaptive-policy-v2`目录，见[补全反馈后的复测](docs/evidence-evaluation-test/harness-adaptive-stage-b-usage.md#8-补齐机器反馈后生成一个新候选)。旧v1仍按旧反馈只读重算，不改Gold或路由评分。

  [C阶段固定候选扩大验证](docs/evidence-evaluation-test/harness-adaptive-stage-c-usage.md)已实现：`adaptive-validation-prepare/freeze`准备并人工分开开发/保留题，`adaptive-validate`默认检查、显式live重复2—3轮，`adaptive-validation-compare`独立重放。锁定B-v2候选，不调用建议器；预算按两组×题数×轮数×3重新明确。14题已确认冻结，首次C因旧模型额度耗尽得到INCONCLUSIVE；更换模型后可显式增加`--allow-model-profile-change`，两组共用新配置并记录逐调用身份，见[新模型复测步骤](docs/evidence-evaluation-test/harness-adaptive-stage-c-usage.md#11-旧模型额度耗尽使用新模型重新对照)。默认仍保留同模型检查，旧实验不改。

  C另可使用`--provider codex-login --codex-model gpt-6.1-sol --allow-model-profile-change`复用本机Codex的ChatGPT登录，见[完整检查与复测命令](docs/evidence-evaluation-test/harness-adaptive-stage-c-usage.md#12-改用本机已经登录的codex)。只换本次C模型代理，正式服务保持原配置；Profile明确CLI调用计数、Token硬限制不受支持，仍需账号自身额度。默认检查不调用模型，live另建`adaptive-validation-codex-v1`，不自动上线。

  现在也可在测试env设置`EVIDENCE_HARNESS_PROVIDER=codex-login`、`EVIDENCE_HARNESS_CODEX_MODEL=gpt-6.1-sol`、`EVIDENCE_HARNESS_ALLOW_MODEL_PROFILE_CHANGE=true`，之后启动命令无需重复这些参数；见[env配置及切回API步骤](docs/evidence-evaluation-test/harness-adaptive-stage-c-usage.md#13-在env中切换codex和原api)。切回只改Provider为`openai-compatible`，继续读取原`LLM_*`配置；CLI优先于env，未配置时仍为原API。只影响C测试，不改变正式服务。

  Codex整批失败时先执行`python scripts/run_evidence_test.py harness codex-probe`零调用检查，再显式`codex-probe --live`以固定假问题调用一次。已修复非致命`item.error`启动提示被误判为工具事件，实际工具及失败终态仍拒绝；新调用记录脱敏事件摘要。见[单次探针步骤](docs/evidence-evaluation-test/harness-adaptive-stage-c-usage.md#14-codex启动事件修复后先单次探针)，旧v1保留，单次成功后才用新v2目录三轮复测。

独立测试环境的聊天可用 `CHAT_LLM_PROVIDER=codex-login` 复用本机 Codex 登录。默认使用 `openai-compatible`，切换后重启测试 API 和分析 worker。详见[测试聊天配置](docs/evidence-evaluation-test/chat-codex-login.md)。

使用 `harness holdout-test` 在固定保留题上对照已冻结参考与候选。默认只预检，追加 `--live` 才调用模型。`harness holdout-compare` 从原始记录独立核分。[运行步骤](docs/evidence-evaluation-test/frozen-holdout-comparison.md)

通过 `harness planner-snapshot-stage` 可登记已测试的规划候选。用 `ADAPTIVE_PLANNER_SNAPSHOT_ID` 选择快照，并通过现有 Shadow 模式试运行。模型配置仍独立选择。[快照操作说明](docs/evidence-evaluation-test/planner-snapshots.md)

  WebSocket连接被重置时，可在测试env设`EVIDENCE_HARNESS_CODEX_TRANSPORT=https`，沿用ChatGPT登录并明确使用HTTPS流；本机已配置。适配器收到error通知后等待真实终态，保留60秒时限和失败/JSON/工具检查。原API不受影响，旧auto模式仍可选择，见[HTTPS操作步骤](docs/evidence-evaluation-test/harness-adaptive-stage-c-usage.md#15-websocket被重置时改用https)。

  隔离worker已改为只使用宿主明确传入的测试配置，不再向上寻找`.env`。首次真实实验受阻后的新目录复测命令见[修复后复测](docs/evidence-evaluation-test/harness-self-improvement-usage.md#9-env隔离问题修复后的复测)，无需修改env或重启服务。

  建议器现使用独立任务对错摘要和v2建议协议，区分“无收益”和“没有错误”，保留有依据的NO_CHANGE；旧根因反馈不改写，新复测使用`self-live-v3`，见[建议器改进后复测](docs/evidence-evaluation-test/harness-self-improvement-usage.md#10-建议器现在怎样区分没收益和没错误)。
  新增开发集有限自主迭代入口：从已核验C来源自动重验Tool参数，把具体约束错误和逐轮独立结果交给建议器；最多三轮，共用预算，只改隔离副本中的规划补充说明。`adaptive-iterate`默认零模型调用，显式live才执行；保留题不进入建议器，不自动上线。见[自主迭代测试步骤](docs/evidence-evaluation-test/harness-adaptive-iteration-usage.md)及[开发方案](docs/evidence-evaluation-test/harness-adaptive-iteration-plan.md)。
  新迭代使用v2短引用：模型选择`R1F001`等本轮编号，反馈和源码的完整哈希由程序绑定及精确映射；格式错误报告字段位置，不猜测补字。旧v1保留原结论，新复测使用`adaptive-iteration-v2`，见[短引用复测步骤](docs/evidence-evaluation-test/harness-adaptive-iteration-usage.md#7-长编号漏字修复后怎么复测)。
  带历史的冻结实验管理入口：`campaign-run`默认零调用，显式live才承接开发历史、逐候选冻结重复测试，并在批次结束后统一比较；`campaign-compare`独立重算，`campaign-lock`只锁合格推荐，`campaign-confirm`单独做固定版本开发确认或保留验收。具体业务修改由建议器自主提出，原门槛、权限及正式服务保持原边界，见[完整启动步骤](docs/evidence-evaluation-test/harness-frozen-candidate-campaign-usage.md)。

  [多候选探索与开发复测](docs/evidence-evaluation-test/harness-exploration-retest-usage.md)：搜索默认6份候选（最多10份），每题每组初测1次；新增`campaign-retest`筛选前2份（最多3份），冻结原样各复测5次（最多10次），整批共享显式额度。`campaign-retest-compare`零调用重算，研究资格与严格推荐资格分开；研究锁不能进入保留集。新入口默认检查，不自动启动live、改env或更新正式服务。

  探索因历史过长停止后，按[继续测试步骤](docs/evidence-evaluation-test/harness-exploration-retest-usage.md#8-遇到retest_source_not_completed后怎样继续)承接旧记录到新目录。新探索v3使用可重建的有界历史摘要，保留全部错误计数及当前轮完整反馈；零调用检查显示建议输入字符数，每轮新增`advisor-memory.json`。旧实验不改状态，复测仍只接受COMPLETED来源，不改env或自动调用模型。
- [显式来源检索修复](docs/2026-10-30-source-scope-grounding-fix.md)：拒绝模型拼造精确短语和混淆历史/当前时间过滤，最多一次参数纠错后继续原任务。
- [证据评估验证报告](docs/2026-10-28-evidence-evaluator-validation.md)：64条合成案例、回归结果与真实模型尚未验收的边界。
- [真实文件证据评估测试](docs/evidence-evaluation-test/real-files.md)：使用自己上传的真实文件，按上传、解析、全文索引、检索、评估执行；附独立覆盖配置与运行步骤。
- [独立测试库与精简env](docs/evidence-evaluation-test/standalone.md)：专用配置、独立文件目录、管理员建库SQL和隔离启动入口，评估等待上限60秒。
- [评估超时与回答校验修复](docs/2026-10-30-evaluation-timeout-and-answer-support-fix.md)：局部原文否定校验、拒绝原因日志及既有预算内的一次回答纠错。
- `docs/2026-09-23-workbuddy-generic-extraction-excel-template-safety-plan.md`：WorkBuddy 提取、旧 XLS 网格预检、完整提取状态恢复和 Excel 版本化发布边界。
- `docs/2026-09-22-workbuddy-confirm-save-recovery-plan.md`：WorkBuddy 确认保存、复杂模板修复及实际验收进度。
  本轮新增迁移 `20260922_0001`，部署必须先迁移再重启 API/worker/MCP，并更新 WorkBuddy 插件至 0.1.29。

- `agent.md`：最高级开发规范，后续开发必须优先遵守。
- `docs/automatic-organization-conversational-access-implementation-plan.md`：当前阶段“上传后自动整理、通过对话访问文件”的直接实施与验收依据。
- `docs/conversational-file-agent-development-blueprint.md`：总体开发蓝图。
- `docs/superpowers/plans/2026-06-24-file-agent-mvp-implementation-plan.md`：MVP 开发计划。
- `docs/database-schema.md`：数据库结构设计。
- `docs/api-contract.md`：API 契约。
- `docs/2026-10-08-workbuddy-l-reverse-page-discovery-plan.md`：WorkBuddy 教授汇总表 L 列从 PDF 末页向前定位的 v3 契约、费用边界与验收。
- `docs/2026-10-08-workbuddy-l-fixed-page25-plan.md`：当前 v4 契约仅检查 PDF 物理第 25 页，取不到时 L 留空，不继续找页。
- `docs/langgraph-runtime-issues.md`：LangGraph Runtime 当前问题与改造路线。
- `docs/adaptive-planner-execution-loop-implementation-plan.md`：Catalog 驱动 Planner、步骤级执行循环、能力建议和 Shadow 灰度的当前实施依据。
- `docs/langgraph-framework-decision.md`：选择 LangGraph 作为 Agent Runtime 底层编排框架的架构决策。
- `docs/file-rename-llm-validation-implementation-plan.md`：重命名差异风险、LLM 证据校验、降级和验收计划。
- `docs/classification-topic-summary-implementation-plan.md`：分类主题摘要优先的候选召回、原文证据校验、开源选型和Shadow上线方案。
- `docs/2026-08-26-confidence-gated-auto-classification-initial-placement-plan.md`：新上传文件在 `ACTIVE` 前进行高置信主分类、首次落位和主动拒识的实施依据。
- `docs/2026-09-10-workdata-classification-rule-optimization-plan.md`、`docs/2026-09-10-classification-optimization-development-spec.md`：分类 v10、唯一 OTHER、直接落位授权和分阶段验收的当前依据。
- `docs/classification-evaluation/README.md`：受控离线分类评测输入、输出和运行方式。
- `docs/managed-original-working-copy-trash-implementation-plan.md`：受管原始目录、工作副本目录、回收站目录、重复上传确认和异步归档导入方案。
- `docs/stage-4-low-resource-two-stage-retrieval-plan.md`：阶段四 CPU-only 两阶段文件检索的边界、数据流与验收依据。
- `docs/stage-5-llm-efficient-evidence-answer-plan.md`：阶段五准确性优先的 LLM 证据回答、引用校验、缓存、前端和验收计划。
- `docs/stage-5-frontend-backend-acceptance-test-cases.md`：阶段五从前端提问到 PostgreSQL、Neo4j、文件系统和日志的验收用例。
- `docs/stage-6-natural-language-correction-shared-file-organization-plan.md`：阶段六自然语言分类纠正、正式分类和共享工作副本整理方案。
- `docs/skills-catalog.md`：项目内 Agent Skill 清单。
- `docs/neo4j-graph-classification-overall-plan.md`：Neo4j 图谱增强分类整体方案。
- `docs/neo4j-graph-classification-v1-implementation-plan.md`：轻量第一版本实施和验收方案。
- `docs/neo4j-graph-classification-v2-implementation-plan.md`：真实图谱验证、相似文件语义召回和 Shadow 评测方案。
- `docs/runbook.md`：本地启动、验证和当前可用接口。
- `docs/file-agent-manual-smoke-test.md`：整项目真实文件系统手工烟测步骤、通过标准和记录模板。
- `docs/windows11-full-cpu-docker-deployment-plan.md`：Windows 11、6 核/32GB、全图片能力 CPU 容器部署方案。
- `deploy/README.md`：基础镜像与代码镜像分层构建、完整离线镜像导出/导入和生产运维命令。

## 本地运行

后端使用当前已配置好的 `/opt/homebrew/anaconda3/envs/py311/bin/python` 环境，不强制创建新虚拟环境。完整运行说明见 `docs/runbook.md`。

```bash
/opt/homebrew/anaconda3/envs/py311/bin/python -m pip install -r requirements.txt
cp .env.example .env
/opt/homebrew/anaconda3/envs/py311/bin/python -m pytest
/opt/homebrew/anaconda3/envs/py311/bin/python -m alembic -c apps/api/alembic.ini upgrade head
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
cd apps/web && npm install && npm test && npm run build && npm run dev
```

WorkBuddy 图片附件桥接试点升级到 0.1.6：图片等待外部提取时，Agent 会领取固定页面、调用 WorkBuddy
腾讯文档 `ocr.extract` 并回填逐页结果，不再只查询状态；未返回的置信度等字段保持 `null`，后端不改为
自行 OCR。更新套件与本地 MCP 代码后完全重启 WorkBuddy；API/worker 和环境变量无须调整。
上传方式及限制见 [附件桥接安装说明](integrations/workbuddy/file-agent-plugin/README.md)。

WorkBuddy 5.5.3 的 Word/PDF/Excel 本地附件现由 MCP 从本轮固定会话记录中的宿主双重引用识别，
流式快照到插件私有 `document-cache` 后复用同一归档链路；不是让 AI 复制路径。
需要把该独立缓存目录加入 `FILE_AGENT_WORKBUDDY_ATTACHMENT_ROOTS`，完全重启 WorkBuddy 并重新发送文件。
本机 DOCX/PDF/XLS 真实消息已验证可识别，实际 GUI 导入结果仍以重新提交后的回执为准。

WorkBuddy 导入适配器位于 `apps/mcp`。当前支持明确授权目录的批次枚举/传输与断点恢复，以及用户已在
WorkBuddy 消息中明确提交、且位于预配置宿主缓存根内的会话附件导入；同时支持逐文件
精确/近似重复确认、外部 OCR 页面领取与回写、显式取消/重试，以及整理后附带读取或总结请求。新通道
无需额外聊天文字；`user_request=null` 仍默认分类、标准化命名、按主分类落位和索引。逻辑根、访问令牌
和启动命令见 `docs/runbook.md`，客户端绝对路径不会发送给后端。该试点入口默认关闭，部署时必须显式
配置 `INTEGRATION_INGEST_ENABLED=true`；关闭时整个集成 API 返回受控不可用错误。

重复候选可调用只读 `duplicate_comparison_get` 获取浏览器对比链接。该链接对应的对比页及两侧预览、下载
无需浏览器登录；任何能够访问 Web 且持有有效链接的人都能读取两侧文件。部署者需要配置用户浏览器可访问的
`INTEGRATION_REVIEW_WEB_BASE_URL`；链接只在重复确认仍有效时可用，查看完成后仍使用原有需登录的
重复确认工具提交“使用已有文件”或“继续上传”。其他文件接口不因此开放匿名访问。

同一MCP还提供已入库文件的只读搜索、固定模式读取、证据问答、搜索澄清恢复、明确重命名以及
OperationPlan查询/确认。搜索不能执行写操作；读取只允许`READ/SUMMARY/EXPLAIN`；明确重命名必须携带
搜索结果中的稳定Document ID与完整原名/新名，并继续由后端执行权限、冲突、修订和审计校验。

Windows PowerShell 在仓库根目录使用当前 Python 环境运行后端测试：

```powershell
python -m pytest
```

测试套件会隔离 `.env` 中的真实受管目录和外部服务，并为 Windows 自动选择短 pytest 临时根；不需要为了
跑单元测试关闭 Neo4j 容器或修改正式受管目录配置。

当前后端会自动读取项目根目录 `.env`。本机 `.env` 已配置为 PostgreSQL：`212.64.14.158:5432/fileAgent`，真实密码不提交到 Git。
后端服务数据库必须使用 PostgreSQL；如果未配置 `DATABASE_URL`，或配置为 SQLite，服务会直接启动失败。
从项目根目录启动后端时必须设置 `PYTHONPATH=apps/api`，否则 Python 无法找到 `apps/api/app` 包。
如果在项目根目录直接执行 `python -m uvicorn app.main:app ...` 且没有设置 `PYTHONPATH=apps/api`，会报 `ModuleNotFoundError: No module named 'app'`。
上传文件先保存到 `FILE_STORAGE_ROOT=./storage/uploads` 暂存目录并创建异步查重任务。无候选时自动异步归档；发现同名、相同内容或高度相似文件时，聊天页逐文件要求用户选择“继续上传”“使用已有文件”或“取消上传”。
文件生命周期固定使用三层名词：`受管原始目录`保存不可变原始文件，`工作副本目录`承载 Agent 的增删改查，`回收站目录`保存可恢复的工作副本删除结果。重命名和移动只改变工作副本路径，不新增 `DocumentVersion`；原始文件始终不变。普通用户可以在 `/chat` 通过自然语言处理同名冲突、移入回收站和恢复文件，所有物理动作都必须先展示并确认 OperationPlan。
所有用户共用唯一物理工作目录：受管资料和上传归档每个文件只导入一份，固定保存于 `shared/<root_key>`，不再按用户 default workspace 复制。所有普通用户可以检索和读取共享 `ACTIVE` 工作副本；用户 default workspace 仍只保存并隔离会话、个人附件上下文、上传来源、反馈和审计。共享目录上的改名、移动、回收站和恢复计划会明确提示其影响范围，仍须由发起用户确认。
服务端结构化日志默认保存到 `LOG_DIR=./logs`，按天生成 `file-agent-YYYY-MM-DD.log`，启动时会删除超过 `LOG_RETENTION_DAYS=7` 天的日志。
旧版 `.doc/.xls` 不再通过不可靠的旧格式直读：系统使用 LibreOffice/`soffice` 在隔离目录和独立 profile 中转换，经 OOXML 与对应解析器校验后，发布为关联 `DocumentVersion` 的 `CONVERTED_DOCX/CONVERTED_XLSX` 持久化派生件。正文抽取、Profile、统计分析、公式校验和重命名分析复用同一派生件；转换器缺失且没有有效历史派生件时返回结构化失败，原件字节始终不变。
上传采用分块流式写入，`UPLOAD_MAX_FILE_SIZE_MB` 是可按部署容量调整的资源保护上限，默认 1024 MB，并非固定业务限制。当前阶段只执行扩展名、基础 MIME、宏和加密风险检查，不实现、也不宣称已执行病毒扫描。
PDF、DOCX 默认启用本地 Docling 结构化解析，并把文档元素和位置写入 `document_elements`；Docling 不可用时自动回退现有解析器。基础图片和扫描 PDF OCR 默认接入腾讯云 `GeneralAccurateOCR`，但只有部署显式配置 `OCR_EXTERNAL_CONTENT_AUTHORIZED=true` 和腾讯云密钥后才允许外发。上线腾讯云 OCR 时保持 `DOCLING_OCR_ENABLED=false`，详细配置见 `docs/runbook.md`。
图片/扫描 PDF 的表格结构抽取可通过 `STRUCTURED_EXTRACTION_LAYOUT_PROVIDER=tencent_cloud_table` 切换到腾讯云 `RecognizeTableAccurateOCR`；该能力复用腾讯云凭证和外发授权，返回可定位的单元格、行列范围和坐标，字段映射与证据校验仍由结构化抽取服务完成。
文件重命名统一生成 `RENAME_WORKING_COPIES` OperationPlan，确认后由工作副本执行器执行；旧的受管原始文件 Native/F2 执行通道和上传暂存重命名通道不再对 Agent 开放。
上传附件通过查重后由独立 worker 归档到受管原始目录；安全默认配置下，`IMPORT` worker 以一次源文件读取完成哈希和原子复制，按 `shared/<root_key>/<源相对路径>` 登记 `ACTIVE` 工作副本，随后由 `ANALYSIS` worker 异步完成正文解析、双摘要、分类和 Chunk 索引。新版分类使用 taxonomy v10：正文证据不足、组织范围不明或解析不完整时仍完成归档，并将唯一 PRIMARY 投影为 `system.other`（显示和物理目录均为“其他”），不创建新的分类“待复核/待分类”队列或目录。`CLASSIFICATION_QUALITY_MODE=shadow` 只记录观察结果；未发布校准产物时只能使用 `conservative_rules`，不得把历史 top1 分数称为已校准概率。用户在聊天、UI/API 或 MCP 中明确提交 `SET_PRIMARY` 或 `MOVE` 后，经对象、版本、revision、taxonomy 和冲突校验即创建带真实授权快照的内部操作并执行，不再要求第二次确认；删除、覆盖、独立重命名、恢复和外发仍保留原确认边界。已经 `ACTIVE` 的文件绝不因规则升级静默迁移。普通受管目录在启动扫描后先由 `SOURCE_ANALYSIS` 建立只读正文与证据索引，每个修订 READY 后自动创建低优先级 `MATERIALIZE` 任务，最终把全部文件同步到共享工作目录。同步未完成期间，检索合并活动工作副本和未物化源侧索引；用户命中的既有物化任务会被提升优先级，同一文件不并发复制。同步不会因不同目录中的同名文件停顿，也不会生成“待整理/待确认”物理目录；同名歧义只在上传、查询或实际使用相关文件时提示选择。后台双摘要默认使用 CPU-only Jieba + LexRank。普通用户不展示内部状态、Skill 或 Tool。对话找文件默认使用 CPU-only 两阶段检索，精确问答仍必须回到原文取证。后续重命名、移动和删除计划必须以 `working_copy_id` 为对象，不能再修改受管原始目录。
每个成功解析的工作副本内容版本会在发布前幂等建立 Chunk/Evidence。当前无 GPU 部署使用 Jieba + PostgreSQL `simple` FTS/GIN + `pg_trgm` 的 CPU 词法索引；`embedding vector(1536)` 只保留空扩展槽，默认 `EMBEDDING_ENABLED=false`，不会下载向量模型或要求应用服务器安装 GPU。后续可接独立 GPU provider 异步回填，不改变已有 Chunk、Evidence 和引用 ID。
默认不启用真实 LLM 调用；如需让对话阶段使用大模型理解用户需求，请在 `.env` 中配置 `LLM_ENABLED=true`、`LLM_API_KEY`、`LLM_BASE_URL` 和 `LLM_CHAT_MODEL`。当前 LLM 客户端使用 OpenAI-compatible Chat Completions 接口。
LLM 启用后，Adaptive Planner 默认运行在 `ADAPTIVE_PLANNER_MODE=shadow`：Legacy Planner 继续产生用户可见结果，Adaptive Planner 只能引用本次 `CatalogSnapshot` 中已启用的 Tool/Skill 并进行只读对比，不会产生第二次 Tool 调用。当前每次 AgentRun 最多规划 3 轮、实际调用 5 次 Tool；高风险步骤遇到确认边界会暂停而不是跳过。现有 Catalog 无法满足明确目标时，可以生成去重、脱敏的能力建议，由 ops/admin 在 `/admin/capability-suggestions` 评审；建议不会自动创建代码或启用 Tool/Skill。
Adaptive 灰度启用后，`hybrid-search` 会把结果数量、后端确认的实际查询条件、索引状态和受控文件 ID 交回 Planner，由 Planner 在三轮预算内决定结束、调整查询或继续读取证据。普通用户只看到最终文件结果和“本次查找采用的条件”，不显示 Skill、Tool 或规划预算。ops/admin 可在 `/admin/agent-runs` 查看中文任务诊断时间线；对应接口为 `GET /api/admin/agent-runs` 和 `GET /api/admin/agent-runs/{agent_run_id}/diagnostics`。
后台普通摘要和分类主题摘要分别由 `DOCUMENT_SUMMARY_PROVIDER=extractive`、`CLASSIFICATION_SUMMARY_PROVIDER=extractive` 控制；这两个默认值不需要 GPU 或模型服务。阶段五的用户问答和完整总结由 `EVIDENCE_ANSWER_PROVIDER=llm` 控制，并且只有 `LLM_ENABLED=true` 时才调用模型；回答必须绑定活动工作副本当前版本的 EvidenceSpan。LLM 关闭或校验失败时只返回带明确限制的原文摘录，不生成猜测答案。表格金额、计数和汇总继续由确定性 `analyze-spreadsheet` 计算。
分类判定默认仍为 `LLM_CLASSIFICATION_MODE=rule_only`。如需让 LLM 在候选分类内做语义判定，可设置 `LLM_CLASSIFICATION_MODE=hybrid`；如需允许 LLM 自由提出新分类路径，还必须显式设置 `LLM_CLASSIFICATION_ALLOW_FREE_PATHS=true`。自由路径仅作为内部诊断建议，不能写入正式 taxonomy、正式 `document_categories` 或用户可见的分类复核队列；当前 taxonomy 无法可靠细分时仍使用 `system.other`。
Neo4j 图谱和图向量默认以 Shadow 模式开启。API 启动只创建 GRAPH 队列任务；一次性 bootstrap 和后续正式分类 Outbox 增量投影由独立 GRAPH worker 执行，连接失败不会阻塞 API、扫描或文件复制。具体步骤见 `docs/runbook.md`。

消息接口需要先注册、登录并携带 `Authorization: Bearer <access_token>`。示例见 `docs/runbook.md`。

除 API 外，三层文件生命周期至少需要独立启动 worker 和 scheduler；需要近实时同步时再启动 watcher：

Windows CMD 可直接执行 `scripts\start-file-agent-workers.cmd`。脚本会先读取项目根 `.env`，把当前
Windows 机器的 `MANAGED_ROOT_*` 路径同步到数据库并真实验证目录可读；预检失败时不会启动任何
worker。预检通过后分别启动 scheduler 和五个合并后的 worker：扫描 worker，负责上传生命周期、
文件操作与工作副本物化的 I/O worker，负责 `SOURCE_ANALYSIS,ANALYSIS` 的文档分析 worker，
`STRUCTURED_EXTRACTION` worker 和 `GRAPH` worker；增加
`--with-watcher` 才会额外启动 watcher。若 Python 不在 PATH，先设置 `FILE_AGENT_PYTHON` 为解释器
绝对路径。脚本无论从哪个当前目录调用都会先切换到仓库根，因此相对
`WORKING_COPY_STORAGE_ROOT=./storage/working-copies` 始终指向仓库内目录。共享开发数据库已有
WorkingCopy 记录但当前机器物理文件缺失时，下一次扫描会重新调度导入并从不可变原件修复本地副本。
生产 Compose 默认以 `SOURCE_ANALYSIS_WORKER_REPLICAS=2` 启动两个源分析副本；每个副本使用带容器
主机名后缀的独立租约身份。普通格式可以并行解析，旧版 `.doc/.xls` 则通过 PostgreSQL advisory lock
在所有副本之间共同遵守 `MANAGED_SOURCE_LIBREOFFICE_CONCURRENCY=1`，不会同时启动多个 LibreOffice。
本地 `scripts\start-file-agent-workers.cmd` 仍默认启动一个分析进程，不受生产副本数配置影响。
MCP/WorkBuddy 固定批次的上传分析使用优先级 20，高于普通受管目录后台分析的 100，低于即时检索的 10；
仍由现有 `SOURCE_ANALYSIS,ANALYSIS` worker 消费，不增加进程或数据库迁移。升级后须重启 API 和旧
分析 worker；旧批次中尚未领取的分析任务会在下一次 `batch_get` 时提升优先级，不会重建文件或任务。
启用WorkBuddy批次附带读取/总结时，还需运行`scripts\start-workbuddy-ingest-worker.cmd`消费独立`AGENT`队列。
以下是 macOS/Linux 的等价分终端命令：

```bash
# 可在不同进程中分别设置 FILESYSTEM_WORKER_QUEUES。SCAN 每完成一批只提交
# SOURCE_ANALYSIS；源侧索引完成即可检索和回答，随后由 MATERIALIZE 后台完成全量工作副本同步。
PYTHONPATH=apps/api FILESYSTEM_WORKER_QUEUES=DUPLICATE_CHECK,ARCHIVE,FILE_OPERATION,MATERIALIZE,IMPORT \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker
PYTHONPATH=apps/api FILESYSTEM_WORKER_QUEUES=SOURCE_ANALYSIS,ANALYSIS,AGENT \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker
PYTHONPATH=apps/api FILESYSTEM_WORKER_QUEUES=STRUCTURED_EXTRACTION \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker
PYTHONPATH=apps/api FILESYSTEM_WORKER_QUEUES=GRAPH \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker
PYTHONPATH=apps/api FILESYSTEM_WORKER_QUEUES=RECONCILE,SCAN \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.file_lifecycle.scheduler
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.file_lifecycle.watcher
```

图片/扫描件动态字段抽取使用 PP-StructureV3 Python SDK，不依赖 MCP。部署时安装
`pip install -e 'apps/api[structured-extraction]'`，配置 `.env` 中的 `PP_STRUCTURE_*` 与
`STRUCTURED_EXTRACTION_*`，执行最新 Alembic 迁移后再启动独立队列。功能默认关闭；详细架构、
安全边界和灰度步骤见 `docs/image-structured-extraction-autonomous-loop-implementation-plan.md`。

当前服务地址：

```text
后端：http://127.0.0.1:8000
前端：http://127.0.0.1:5173
```

前端开发端口固定为 `5173`，如果端口被占用，请先停止占用进程，或同步调整 Vite 端口、`VITE_API_BASE_URL` 和后端 CORS 白名单。

## 可选共享累计表格 Demo

共享图片、Word、PDF 累计表格 Demo 已增加独立 `structured_dataset_*` MCP 工具。新文档通道由 WorkBuddy
宿主读取原文，File Agent 验收证据、累计查询并导出版本化 XLSX；所有登录用户可共同操作，不增加授权流程。
默认关闭；先执行到迁移 `20260920_0002`，再在 API 与 MCP 进程同时设置
`WORKBUDDY_STRUCTURED_DATASET_DEMO_ENABLED=true` 和 `WORKBUDDY_DOCUMENT_EXTRACTION_ENABLED=true`。
旧图片兼容路径只需原 Demo 开关。启动和试用见
[Demo 操作说明](docs/2026-09-18-workbuddy-structured-dataset-demo.md)。

并行的 WorkBuddy 完整 Excel 回传路径使用独立 `excel_writeback_*` 工具与
`file-agent-excel-writeback` Skill；服务端 `structured_dataset_*` 工具仍保留，但当前 WorkBuddy 插件不再提供通用累计表 Skill。
2026-09-28 起，Excel 新建、按文件名续写及定向更正默认在证据和版本校验通过后直接发布；
仅用户明确要求先复核时才等待人工确认。重复文件仍须用户决定。新上传 Excel 始终建立独立新目标，
只有本轮没有新目标上传且指定已有文件名时才向旧表追加。详见
[Excel 直写与目标选择修订](docs/2026-09-28-workbuddy-excel-direct-save-and-target-selection.md)。
API/MCP 两侧额外设置 `WORKBUDDY_EXCEL_WRITEBACK_ENABLED=true` 后启用；仍需保留结构化数据集开关。
新路径由 WorkBuddy 本地定向写入 XLSX、服务端校验并发布同名新版本；设计与限制见
[完整文件回传方案](docs/2026-09-23-workbuddy-excel-writeback-proposal.md)。

教授业绩汇总当前由 WorkBuddy `file-agent-a-i-scoped-excel` 处理可核验的 B–I 与 L 列，其他列不填写。
插件已移除通用累计表 `file-agent-structured-dataset` Skill；按文件名追加仍由 B–I/L 定向 Skill 执行，
手工补全后回传由 `file-agent-manual-excel-revision` 执行。
2026-10-09 起，插件已移除 `file-agent-full-professor-excel` 与 `file-agent-sealed-item-extraction` Skill；
明确要求 A–AA 全列、盖章属实项目提取或印章核验的请求须报告当前插件不支持，不得自动缩小为定向填表。
原完整列设计保留为[历史方案](docs/2026-09-30-workbuddy-j-aa-incremental-extraction-plan.md)。
针对已验收 PDF 的定向读取，`structured_dataset_source` 可选 `mode=INDEX` 返回无正文区段目录，
再用 `unit_orders` 只取本轮需要的已保存正文；省略参数仍返回原完整结果。此读取不重新 OCR，
字段、印章和版本校验均保持原规则。新用法需同步部署 API、MCP 与 WorkBuddy Skill。

## MVP 目标

```text
用户登录并进入 /chat
-> 用户发送文件工作指令并上传文件
-> LangGraph 创建 AgentRun
-> Agent 选择 Skill 并通过白名单 Tool 执行
-> 系统保存原件、版本和派生件
-> 系统解析、切分、提取证据并建立 CPU 词法索引；embedding 默认关闭、后续可扩展
-> 系统生成多标签分类、ChangeSet 和逐文件回执
-> 用户可进行证据问答、查看引用、提交反馈
-> 高风险操作先生成 OperationPlan，确认后才执行
-> admin/ops 处理反馈、重处理文件并维护模型配置
```

第一版不做完整 Neo4j 图谱、Graphiti 记忆、自动 Skill 演化或外部多智能体平台，但从第一版开始必须使用 LangGraph，并保留 AgentRun、Tool 调用、ChangeSet、OperationPlan 和审计边界。

登录数据库
```
psql -h 172.17.16.2 -U fileagent_user -d fileAgent
```
### WorkBuddy Excel 回传发布加固（2026-09-24）

本节提及“已发布行更正必须人工确认”的旧策略由 2026-09-28 修订取代；其他发布安全检查仍保留。

新旧累计 Excel 发布、已发布行更正及旧 `.xls` 异步格式提升共用持久化发布记录。部署新代码前必须先执行 `python -m alembic -c apps/api/alembic.ini upgrade head`（目标 head：`20260924_0002`），随后重启 API 和 `STRUCTURED_EXTRACTION` worker；真实 WorkBuddy 回传前还需更新 MCP/插件。已发布行更正使用独立 `excel_writeback_correction_*` 工具，必须先展示逐格差异并确认；新行直接保存规则不变。发布中任务显示 `PUBLISHING`，当前文件下载返回 423，文件列表的 `publication_status` 显示待同步或需修复状态；只有同名可见文件完成哈希核验后才返回 `COMPLETED`。新回传端点总请求体上限 36 MiB，单个 XLSX 上限 32 MiB；具体部署与恢复操作见 `docs/runbook.md`，不得通过删除目标文件或直接改数据库状态来重试。
