# File Agent Runbook

`harness chat-e2e-run` 在独立测试库按最终聊天回执核对文件、要点和引用。`harness chat-e2e-improve --live` 基于开发集提出一版候选并真正复测，`harness chat-e2e-compare` 零模型调用独立复算。[端到端测试和改进入口](evidence-evaluation-test/harness-chat-end-to-end.md)

独立测试可用 `EVIDENCE_SHADOW_LLM_PROVIDER=codex-login` 让在线证据评估与聊天共用 `CHAT_CODEX_MODEL`。`evidence_evaluation.shadow` 记录实际选择的配置身份，固定证据包的离线 API 评估有自己的入口。[统一模型复测](evidence-evaluation-test/planner-0001-rollout.md#统一模型后的复测)

Harness 多轮策略使用 `harness multi-round-tune` 读取三份独立测试数据，默认零调用。`--live` 仅调用建议器，候选在开发轨迹上回放。`harness multi-round-compare` 校验封存文件并复算分数。[多轮策略操作](evidence-evaluation-test/harness-multi-round-policy.md)

规划策略快照以内容散列保存。`harness planner-snapshot-stage` 从封存实验登记，`planner-snapshot-show --id` 校验落盘。配置快照 ID 后重启对应服务，可以从 Shadow 观察，再由操作者逐步启用。回退时选择之前的 ID 或清空 ID。[配置、核对与回退](evidence-evaluation-test/planner-snapshots.md)

冻结保留题使用 `harness holdout-test` 选择候选批次、版本、冻结题集和本次总预算。默认零模型调用，追加 `--live` 运行配对首轮规划。`harness holdout-compare` 可独立复算，原保留题和新增题分别出分。[命令及预算说明](evidence-evaluation-test/frozen-holdout-comparison.md)

独立测试环境可用 `CHAT_LLM_PROVIDER=codex-login` 切换聊天模型。配置 `CHAT_CODEX_MODEL` 和传输方式后，通过测试启动器重启 API 和分析 worker。聊天代理可通过 `CHAT_CODEX_PROXY_URL` 单独指定。切回原 API 时设置 `CHAT_LLM_PROVIDER=openai-compatible`。适用范围与操作见[测试聊天使用本机 Codex 登录](evidence-evaluation-test/chat-codex-login.md)。

`repair-freeze`可通过`recorded-contract-diagnostics-v2`诊断引用承接已完成的开发`repair-test`：宿主重验来源、版本及身份后，将最新反馈交建议器，不手写成绩。新批次协议v3，已知旧v1/v2保持只读兼容。一次建议及固定复测的预算、停止条件见[有限改进](evidence-evaluation-test/harness-contract-final-attempt-plan.md)。

Harness提示优化启动前新增范围检查：`harness optimization-scope --source <已完成C实验> [--output <新实验目录>]`。默认零模型调用，保留全量开发题和原分数；campaign-run、campaign-loop和adaptive-iterate的CLI在固定分支或未核验范围阻塞时返回SCOPE_BLOCKED，live也不请求模型。操作说明见[范围检查](evidence-evaluation-test/harness-optimization-scope-usage.md)。

Harness 逐版自修复测试使用独立 `repair-*` 协议：冻结与真实对照分开授权，每个安全冻结版本都有结果，不按分数筛选，不自动留用。Windows 命令、预算和停止规则见[逐版本测试](evidence-evaluation-test/harness-frozen-repair-versions-usage.md)。旧入口保持原样。

冻结生成 v2 在同一预算内记录单版调用失败并继续下一版，连续基础设施失败到阈值或账号访问受限时停止。部分冻结不会再报告为全部已就绪；已知 v1 的0001等已有版本仍可独立测试，不覆盖旧目录。

保留旧方案的 Harness 改进：使用 `campaign-loop --reference <旧实验目录>`，首次同条件重测、完整说明继承、严格复测后才更新研究起点。旧参考和生产策略不会覆盖；原命令不传该参数仍走旧协议。Windows 命令和结果说明见[参考方案模式操作步骤](evidence-evaluation-test/harness-reference-candidate-usage.md)。

Windows Harness 现使用本机 Python，不需要 Docker。运行 `.\scripts\run_harness_windows.ps1 -Action Check -Python <python.exe>`，再运行 `-Action Acceptance`。两者默认不调用真实模型；Codex 登录可用 `-CheckModelLogin` 单独检查。边界及自动循环命令见 [Windows 本地 Python 步骤](evidence-evaluation-test/harness-windows-local-python-plan.md)。

Harness自动循环：`campaign-loop --source ... --output ... --max-requests ...`只做零调用检查，显式live才按总预算自动探索、固定复测、读取新反馈再探索；默认最多2循环、4小时执行时限，所有阶段领取剩余额度，不自动续费、上线或进入保留集。`campaign-loop-compare`只读重算，进行中仅显示UNFINALIZED及暂存进度。完整参数与文件位置见[自动循环操作文档](evidence-evaluation-test/harness-auto-loop-usage.md)。

Harness代理配置与v4测试步骤见[代理修复文档](evidence-evaluation-test/harness-proxy-fix.md)：`EVIDENCE_HARNESS_PROXY_URL`仅供独立harness子进程使用；不自动抓取系统代理，不修改API/worker网络行为。修复后单次真实探测通过，整批测试仍须显式live及使用新目录。

本文记录当前项目的本地启动、验证方式和可用接口。后续如果端口、命令、环境依赖、启动顺序或接口能力发生变化，必须同步更新本文和 `README.md`。

Harness实验补充：新探索v3会给建议器生成有长度上限的历史视图，完整原始记录仍保留，所有错误参与计数，当前反馈及Tool契约不裁剪；每轮`advisor-memory.json`可独立重建。零调用检查显示输入字符数，摘要不改变评分、预算、R035限制或复测完成条件。`frozen-exploration-v1`因历史过长为STOPPED，应按[操作步骤第8节](evidence-evaluation-test/harness-exploration-retest-usage.md#8-遇到retest_source_not_completed后怎样继续)承接到新`frozen-exploration-v2`，完成后才进入复测；不改env、不重启服务、不自动调用模型。方案见[历史长度修复](evidence-evaluation-test/harness-advisor-history-budget-plan.md)。

整项目发布前的真实文件系统烟测、测试数据矩阵和逐项通过标准见
`docs/file-agent-manual-smoke-test.md`。本文只维护启动与运行方式，不能替代烟测手册。

## 1. Python 环境

### WorkBuddy 0.1.29 配套升级（2026-09-22）

使用既有 Python 环境，在 `apps/api` 执行 `python -m alembic upgrade head`，确认迁移到 `20260922_0001`，
再重启 API、处理队列 worker 和 MCP。安装新版 WorkBuddy 插件后重新建立会话，不在旧会话使用缓存工具 schema。
新版支持复杂模板显式 `layout.header_range/data_range`；不要把固定示例坐标直接套到其他模板。
正文草稿位于 MCP 下载缓存的 `extraction-drafts` 子目录，含原文及租约，仅供本机受控工具恢复；
不能放入公开 HTTP 目录或提交到仓库，确认/重试期间不要清理。任务终结后可由管理员按本机数据保留策略清理。
部署与真实宿主验收进度以 `docs/2026-09-22-workbuddy-confirm-save-recovery-plan.md` 为准。

后端使用用户当前已经配置好的 `/opt/homebrew/anaconda3/envs/py311/bin/python` 环境，不强制创建新虚拟环境，不强制切换到 `uv`、Poetry 或其他包管理方式。

当前已验证的运行方式是在项目根目录执行命令，避免进入 `apps/api` 后 shell 解析到不同的 Python 解释器。

安装后端依赖：

```bash
/opt/homebrew/anaconda3/envs/py311/bin/python -m pip install -r requirements.txt
```

当前根目录 `requirements.txt` 包含后端运行、数据库 migration、测试和 PostgreSQL 连接所需依赖。`apps/api/pyproject.toml` 保留为后端包元数据；本地启动优先使用上面的 `requirements.txt` 安装命令。

首次配置本地环境时复制环境变量模板：

```bash
cp .env.example .env
```

后端启动和 migration 会自动读取项目根目录 `.env`。真实密码只保存在本地 `.env`，不要提交到 Git。

## 2. 运行测试

在项目根目录执行：

```bash
/opt/homebrew/anaconda3/envs/py311/bin/python -m pytest
```

Windows PowerShell 使用当前已配置的 Python 环境：

```powershell
python -m pytest
```

测试必须从仓库根目录和 `apps/api` 两种位置得到相同结果。Windows 下 pytest 会自动使用短临时根目录；
测试进程同时隔离项目 `.env` 中的真实受管目录和外部服务配置，避免普通单元测试扫描用户文件或连接外部服务。

当前期望结果：

```text
全部自动化测试通过；只保留有明确外部环境原因的 skipped 项
```

当前跳过项是需要真实外部执行器或独立环境的既有集成测试。Paddle、PyMuPDF 等依赖可能输出弃用或
环境兼容警告；只要没有失败项，不影响当前自动化验收结论。Windows 无符号链接权限时允许额外跳过
`test_path_policy_rejects_symlink_escape`，但必须显示明确的权限原因。

前端展示逻辑和正式构建分别执行：

```bash
cd apps/web
npm test
npm run build
```

`npm test` 使用 Node 原生测试和 Vite SSR 验证统一文件回执的阶段边界与搜索结果逻辑身份，不访问后端或外部服务。

## 3. 数据库

当前后端已经持久化 user、default workspace、message、AgentRun 和 ToolInvocation。

当前本机后端数据库连接：

```text
postgresql+psycopg2://fileagent_user:<password>@212.64.14.158:5432/fileAgent
```

当前已验证该 PostgreSQL 实例可连接，返回数据库 `fileAgent`、用户 `fileagent_user`、PostgreSQL `16.14`。

后端服务数据库必须使用 PostgreSQL。未配置 `DATABASE_URL`，或将 `DATABASE_URL` 配置为 SQLite，服务会直接启动失败。测试代码可以继续使用隔离的内存 SQLite，但运行中的 API 服务不得使用 SQLite。

如需使用项目自带 Docker PostgreSQL + pgvector：

```bash
docker compose up -d postgres neo4j
export DATABASE_URL='postgresql+psycopg2://file_agent:file_agent_dev@127.0.0.1:5432/file_agent'
export AUTO_CREATE_TABLES=false
/opt/homebrew/anaconda3/envs/py311/bin/python -m alembic -c apps/api/alembic.ini upgrade head
```

本地 Neo4j 使用 `.env` 中的 `NEO4J_PASSWORD`，HTTP 管理页为 `http://127.0.0.1:7474`，Bolt 地址为
`bolt://127.0.0.1:7687`。启动后先执行 `docker compose ps`，确认 `file-agent-neo4j` 为 `healthy`；
Neo4j 容器只保存可重建图投影，不能替代 PostgreSQL 事实源。示例 compose 只绑定 `127.0.0.1`，且
`.env.example` 不提供默认 Neo4j 密码；复制配置后必须先填写强密码，不能把数据库端口直接暴露到公网或
局域网。

对当前 `.env` 指向的 PostgreSQL 执行 migration：

```bash
/opt/homebrew/anaconda3/envs/py311/bin/python -m alembic -c apps/api/alembic.ini upgrade head
```

Docker 生产环境中必须从容器内的仓库根目录 `/app` 显式指定 Alembic 配置文件；直接执行 `alembic upgrade head` 会因为找不到 `script_location` 失败：

```bash
docker compose -f deploy/docker-compose.production.yml exec -w /app api python -m alembic -c apps/api/alembic.ini upgrade head
```

如果已经在 `deploy/` 目录内执行 compose 命令，则使用：

```bash
docker compose exec -w /app api python -m alembic -c apps/api/alembic.ini upgrade head
```

当前 `.env` 中 `AUTO_CREATE_TABLES=false`，应通过 Alembic migration 管理数据库结构。

## 4. 启动后端服务

在项目根目录执行：

```bash
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

也可以在 `apps/api` 目录执行：

```bash
/opt/homebrew/anaconda3/envs/py311/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

配置层会从当前目录向上查找 `.env`，因此上述两种方式都会读取项目根目录 `.env` 并连接 PostgreSQL。

从项目根目录启动后端时必须设置 `PYTHONPATH=apps/api`，否则 Python 只能在根目录查找 `app` 包。
如果在项目根目录执行 `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000` 且没有设置 `PYTHONPATH=apps/api`，会报 `ModuleNotFoundError: No module named 'app'`。

服务地址：

```text
http://127.0.0.1:8000
```

message、AgentRun 和 ToolInvocation 会写入当前 `DATABASE_URL` 指向的数据库。
上传文件会写入 `FILE_STORAGE_ROOT`，默认是 `./storage/uploads`。
`extract-document-text` 会把解析结果写入 `document_extraction_runs` 和 `document_pages`。

成功解析的活动工作副本会继续建立 `document_index_runs`、`document_chunks` 和 `evidence_spans`。
当前阶段不需要 GPU，默认配置为：

```dotenv
RETRIEVAL_MODE=lexical
CHINESE_TOKENIZER=jieba
DOCUMENT_CHUNK_MAX_CHARS=1200
DOCUMENT_CHUNK_OVERLAP_CHARS=120
DOCUMENT_INDEX_MAX_CHARS=50000000
DOCUMENT_INDEX_MAX_CHUNKS=50000
EMBEDDING_ENABLED=false
EMBEDDING_PROVIDER=disabled
TWO_STAGE_RETRIEVAL_ENABLED=true
RETRIEVAL_DOCUMENT_CANDIDATE_LIMIT=30
RETRIEVAL_DOCUMENT_DETAIL_LIMIT=12
RETRIEVAL_CHUNK_LIMIT_PER_DOCUMENT=3
RETRIEVAL_CHUNK_GLOBAL_LIMIT=24
RETRIEVAL_STATEMENT_TIMEOUT_MS=2000
```

`DOCUMENT_INDEX_MAX_CHARS` 和 `DOCUMENT_INDEX_MAX_CHUNKS` 是可调整的 worker 资源预算，不是上传业务
限制；超出预算时原件和工作副本保持不变，检索状态进入待处理，后续可由分批索引 worker 接管。
Jieba 在应用层生成中文词项，PostgreSQL 使用 `simple` FTS/GIN 和 `pg_trgm`；不要在 File Agent API
进程安装或加载 embedding 模型。后续如接独立 GPU 推理服务，先实现受控 provider 和异步回填任务，
再把 `RETRIEVAL_MODE` 调整为 `hybrid`。关闭或回填失败时必须继续使用词法索引。

阶段四的 `document_search_profiles` 是可重建的工作副本级瘦检索投影。工作副本固定属于唯一
`SYSTEM_SHARED` 系统工作区并使用 `shared/<root_key>` 存储前缀；用户 default workspace 只保存会话和
上传来源，不能导致同一原始文件被重复复制。执行 migration 后，上传导入、
重命名/移动、恢复、摘要完成和分类建议写入会在同一事务更新投影；旧数据可由
`DocumentSearchProfileService.backfill_profiles()` 或 `reconcile_profiles()` 幂等补齐。生产迁移完成后，
用以下两类对话烟测确认：上传后搜索文件名或分类主题；再搜索仅出现于原文中的短语，确认系统能返回
可打开的文件卡和页码/Sheet 位置。检索可以返回唯一共享工作目录中的 `ACTIVE` 文件，但不可出现其他
用户的个人会话或上传来源，也不可出现回收站或旧版本文件。

阶段四新增迁移为 `20260724_0001_create_document_search_profiles` 和
`20260724_0002_finalize_document_search_profiles`。部署前先确认只有一个 head：

```bash
python -m alembic -c apps/api/alembic.ini heads
```

在隔离的 PostgreSQL 开发库上，可验证升级、降级和再次升级；禁止在含有需要保留业务数据的库上直接
执行 downgrade：

```bash
python -m alembic -c apps/api/alembic.ini upgrade head
python -m alembic -c apps/api/alembic.ini downgrade 20260723_0001
python -m alembic -c apps/api/alembic.ini upgrade head
```

上传接口使用临时文件和分块流式写入，不会把整份文件一次性读入内存。以下参数只用于部署资源保护，
可以根据磁盘、并发和 worker 容量调整，不应被解释为学校业务文件的固定大小限制：

```dotenv
UPLOAD_MAX_FILE_SIZE_MB=1024
UPLOAD_CHUNK_SIZE_BYTES=1048576
UPLOAD_ALLOWED_EXTENSIONS=pdf,doc,docx,xls,xlsx,xlsm,txt,md,csv,png,jpg,jpeg,tif,tiff,bmp,webp
```

当前阶段只检查受支持扩展名、基础 MIME 一致性、Office 宏标记和文件加密状态。没有接入病毒扫描
引擎，回执和日志不得把上述检查表述为“已通过病毒扫描”。

服务端结构化日志会写入 `LOG_DIR`，默认 `./logs`。日志文件按天生成：

```text
logs/file-agent-YYYY-MM-DD.log
```

每行是一条 JSON，包含 `request_id`、`agent_run_id`、`user_id`、`conversation_id`、`tool_name`、`document_id`、`status`、`duration_ms` 和 `error_code` 等字段。启动时会按 `LOG_RETENTION_DAYS` 清理超过保留期的旧日志，默认保留 7 天。

文件检索会额外记录 `retrieval.route.selected`、`retrieval.query.parsed`、
`retrieval.scope.resolved`、`retrieval.stage1.*`、`retrieval.chunk_fallback.*`、
`retrieval.stage2.*`、`retrieval.evidence.*` 和 `retrieval.search.completed`。这些事件只保存
查询长度、不可逆短指纹、候选数、Chunk 数、证据数和结果数，不保存用户查询原文或文件正文。
历史工作副本自动补建索引时记录 `working_copy.search_repair.*` 和 `document.index.*`，用于区分
扫描未入队、解析失败、正文索引失败和文件级投影失败。

Windows CMD 从仓库根启动项目后，可以直接检查：

```cmd
findstr /I /C:"retrieval." /C:"working_copy.search_repair" logs\file-agent-*.log
```

如果显式配置了绝对 `LOG_DIR`，日志以该目录为准；相对 `LOG_DIR` 始终相对于启动对应进程时的当前
目录，因此推荐 API 和 worker 都从仓库根启动。

## 4.1 LLM 配置

默认 `LLM_ENABLED=false`，消息入口会继续使用确定性 Planner，便于本地开发和测试稳定运行。

如需在对话阶段启用 LLM 理解用户需求，请在项目根目录 `.env` 中增加：

```text
LLM_ENABLED=true
LLM_PROVIDER=openai_compatible
LLM_API_KEY=<your-api-key>
LLM_BASE_URL=<openai-compatible-base-url>
LLM_CHAT_MODEL=<chat-model-name>
LLM_TIMEOUT_SECONDS=30
LLM_CLASSIFICATION_MODE=rule_only
LLM_CLASSIFICATION_ALLOW_FREE_PATHS=false
DOCUMENT_SUMMARY_PROVIDER=extractive
CLASSIFICATION_SUMMARY_PROVIDER=extractive
CHAT_DOCUMENT_SUMMARY_PROVIDER=llm
# 最终回执 LLM 只使用后端已验证的摘要，设为 disabled 时仍展示完整确定性回执。
AGENT_RECEIPT_SUMMARY_PROVIDER=llm
EVIDENCE_ANSWER_ENABLED=true
EVIDENCE_ANSWER_PROVIDER=llm
EVIDENCE_ANSWER_PROMPT_VERSION=evidence-answer-v1
EVIDENCE_ANSWER_SCHEMA_VERSION=evidence-answer-schema-v1
EVIDENCE_ANSWER_MAX_DOCUMENTS=12
EVIDENCE_ANSWER_MAX_ITEMS=48
EVIDENCE_ANSWER_MAX_INPUT_CHARS=120000
EVIDENCE_ANSWER_MAX_CALLS=3
EVIDENCE_ANSWER_REPAIR_CALLS=1
EVIDENCE_ANSWER_CACHE_ENABLED=true
ADAPTIVE_PLANNER_MODE=shadow
ADAPTIVE_PLANNER_ROLLOUT_PERCENT=0
ADAPTIVE_PLANNER_SHADOW_SAMPLE_PERCENT=100
ADAPTIVE_PLANNER_SCHEMA_VERSION=planner-decision-v1
OCR_ENABLED=true
OCR_PROVIDER=tencent_cloud
OCR_EXTERNAL_CONTENT_AUTHORIZED=true
TENCENT_CLOUD_OCR_SECRET_ID=<your-secret-id>
TENCENT_CLOUD_OCR_SECRET_KEY=<your-secret-key>
TENCENT_CLOUD_OCR_REGION=ap-guangzhou
TENCENT_CLOUD_OCR_ENDPOINT=ocr.tencentcloudapi.com
TENCENT_CLOUD_OCR_ACTION=GeneralAccurateOCR
TENCENT_CLOUD_OCR_TIMEOUT_SECONDS=30
TENCENT_CLOUD_OCR_MAX_RETRIES=2
TENCENT_CLOUD_OCR_MAX_QPS=2
TENCENT_CLOUD_OCR_MAX_IMAGE_BYTES=10485760
OCR_LOCAL_FALLBACK_ENABLED=false
OCR_PADDLE_MODEL_SOURCE=BOS
OCR_LLM_ENABLED=false
OCR_LLM_FALLBACK_QUALITY_THRESHOLD=0.68
DOCLING_ENABLED=true
DOCLING_FORMATS=pdf,docx
DOCLING_OCR_ENABLED=false
# 图片/扫描 PDF 表格结构 Provider：pp_structure_v3 或 tencent_cloud_table。
STRUCTURED_EXTRACTION_LAYOUT_PROVIDER=tencent_cloud_table
TENCENT_CLOUD_TABLE_OCR_MAX_QPS=2
```

当前客户端调用 OpenAI-compatible `/chat/completions` 接口，并要求模型返回符合 `UserIntentPlan` 的 JSON 对象。上传阶段的 deterministic ingest 不依赖 LLM；对话阶段启用 LLM 后，会先理解用户需求，再通过白名单 Tool 读取 `document_insights` 或执行后续受控工具。

Adaptive Planner 使用独立的 `PlannerDecision` 契约，并且只能引用请求级 `CatalogSnapshot` 中存在、已启用且
被 SkillManifest 允许的 Tool。三种运行模式为：

```text
legacy：只运行现有 Planner。
shadow：现有 Planner 产生用户可见结果，Adaptive Planner 只生成并校验决策，不调用 Tool。
enabled：按用户稳定哈希和 ADAPTIVE_PLANNER_ROLLOUT_PERCENT 灰度启用 Adaptive Planner；
         未命中用户继续进入 Shadow，Adaptive 失败时先回退 Legacy，再回退确定性 Planner。
```

默认保持 `shadow` 且灰度比例为 0。只有生产 Shadow 指标满足
`docs/adaptive-planner-execution-loop-implementation-plan.md` 的安全门槛后，才允许逐步调整为
5%、25%、50%、100%。每次运行最多规划 3 轮、调用 5 次 Tool；同名 Tool 加规范化输入的重复调用会在
执行前拒绝，高风险 Tool 在未确认时会暂停当前步骤，不继续后续步骤。

部署本版本前必须执行迁移 `20260730_0001_add_adaptive_planner_catalog`。该迁移新增
`capability_suggestions`、`planner_shadow_comparisons`，并给 `agent_runs` 增加 Planner 模式、
schema 版本与 Catalog 指纹。服务启动时会交叉校验 `skills/*/manifest.json` 与代码白名单；存在未知
Tool 或缺少 `SKILL.md` 时会关闭式启动失败。

能力缺口建议的管理接口为：

```text
GET  /api/admin/capability-suggestions
GET  /api/admin/capability-suggestions/{suggestion_id}
POST /api/admin/capability-suggestions/{suggestion_id}/review
GET  /api/admin/planner-shadow/metrics
```

ops/admin 可以查看并评审；只有 admin 可以标记为接受或已实现。即使标记为接受，也不会自动生成代码、
注册 Tool、修改 SkillManifest 或扩大权限。前端入口为 `/admin/capability-suggestions`。Shadow 指标
接口只返回当前最新 Catalog/schema 批次的指纹、schema、决策、范围、风险与确认一致率以及错误计数；
Shadow 生成失败和校验失败也会进入分母。接口不返回 Prompt、正文或 Tool 输入，也不能通过该接口切换
灰度。

任务诊断的管理入口为 `/admin/agent-runs`，仅允许 ops/admin 使用。页面把 AgentRun、
ToolInvocation、FilesystemJob 和同一份 JSONL 结构化日志合并为中文时间线，显示处理阶段、状态、原因
和建议操作，不展示文件正文、绝对路径、密钥或完整 Prompt。接口为：

```text
GET /api/admin/agent-runs
GET /api/admin/agent-runs/{agent_run_id}/diagnostics
```

当自然语言任务启用 Adaptive 灰度时，Catalog 内的成熟检索、文件读取、分类、重命名计划和工作副本
删除/恢复/移动计划 Tool 执行后，都会把统一脱敏观察交回 Planner。观察只包含状态、数量、后端授权的
文件范围、证据/分类数量及确认或异步状态，不包含正文、文件名、路径和内部 ID。Planner 在最多 3 轮
规划、5 次 Tool 调用预算内决定结束、继续/切换 Tool 或澄清；相同 Tool 输入不会重复执行。生成
OperationPlan 或异步任务后，后端停止本轮副作用循环；`confirmed-file-action` 不在 Catalog 中，只能由
用户确认后的后端 API 调用。普通用户仍只看到现有任务回执、证据和计划卡片，不展示 Planner、Skill、Tool
或内部任务 ID。当前消息包含完整文件名时，该文件名直接构成硬范围，不依赖上一轮搜索上下文。
观察中的允许决策由后端强制校验，不能只依赖模型遵守 Prompt。只读 Tool 失败可在预算内换 Tool 或请求
澄清；有副作用 Tool 失败以及已生成 OperationPlan 的场景只允许结束或澄清。模型在重规划阶段异常时，
系统保留已有验证结果并结束，不会通过 Legacy Planner 重新执行原始副作用请求。

`AGENT_RECEIPT_SUMMARY_PROVIDER=llm` 会在最终回执节点增加一段自然语言说明，但该调用仅收到后端验证的
结果类型和状态。文件名、数量、相对路径、页码、工作表、单元格、OperationPlan 明细仍由确定性 Tool
结果与现有聊天卡片展示；证据回答不会被该通用回执模型二次改写。设为 `disabled` 时只保留确定性回执，
无需执行数据库迁移。

上传导入和分类阶段的持久化双摘要默认使用 `extractive` Provider：本地 Jieba 分词后以有候选上限的
LexRank 选择可定位原文句子，不下载模型、不要求 GPU，也不会因为 `LLM_ENABLED=true` 自动外发正文。
阶段五开始，用户明确提出“总结、讲解、询问正文事实”等任务时，优先通过
`EVIDENCE_ANSWER_PROVIDER=llm` 调用带引用校验的证据回答服务；设置为 `disabled` 时只返回确定性
证据摘录。`CHAT_DOCUMENT_SUMMARY_PROVIDER` 只保留旧兼容路径。只有部署已经获得文件正文模型处理
授权时，才可以把
`DOCUMENT_SUMMARY_PROVIDER` 或 `CLASSIFICATION_SUMMARY_PROVIDER` 显式改为 `llm`。旧配置值
`openai_compatible` 会兼容映射为 `llm`，但新配置统一使用 `llm`。

阶段五将 Chunk 索引升级为 `document-chunk-index-v2`，Evidence quote 覆盖完整 Chunk。升级代码和
数据库迁移后必须同时启动 scheduler、`RECONCILE,SCAN` worker、`SOURCE_ANALYSIS,ANALYSIS` worker 与
包含 `MATERIALIZE,IMPORT` 队列的生命周期 worker；历史 v1 索引会被
识别为待修复并重建。重建完成前全文总结明确返回 `INDEX_PENDING`，不会把旧 500 字符证据冒充完整
总结。

基础 OCR 默认使用腾讯云 `GeneralAccurateOCR`。图片文件会直接进入 OCR；PDF 原生文本为空时先由 PyMuPDF 按页渲染，再逐页调用腾讯云，并把识别文本写入 `document_pages.text_content`。腾讯云 Provider 只有在 `OCR_EXTERNAL_CONTENT_AUTHORIZED=true` 且 SecretId/SecretKey 完整时才允许外发；密钥只能放在真实 `.env` 或服务器密钥管理系统，不得提交到 Git。`OCR_LOCAL_FALLBACK_ENABLED=false` 时腾讯云失败不会静默切换到 PaddleOCR。历史解析运行继续保留，但 Provider、Docling OCR 和本地 fallback 配置已进入解析指纹，下一次读取或管理员重处理不会复用不兼容的旧 OCR 页面。

本次基础 OCR Provider 切换不新增数据库表或字段，不需要单独执行数据库迁移；部署时需要先安装更新后的 `requirements.txt`，再修改真实 `.env` 并重启 API、SOURCE_ANALYSIS/ANALYSIS worker。受管源文件若已有旧 OCR 解析结果，会按新解析指纹异步重建，不需要删除历史页面或解析运行。

PDF、DOCX 默认使用 Docling 进行本地结构化解析，并将标题、章节、正文、页眉页脚和位置元素写入 `document_elements`。腾讯云基础 OCR 上线时必须保持 `DOCLING_OCR_ENABLED=false`，否则扫描 PDF 可能先由 Docling 本地 OCR 处理而不会进入腾讯云；Docling 缺失、转换失败或正文为空时自动回退现有 PyMuPDF/python-docx 解析器。表格结构抽取通过 `STRUCTURED_EXTRACTION_LAYOUT_PROVIDER` 选择：`pp_structure_v3` 继续使用本地 PP-StructureV3，`tencent_cloud_table` 使用腾讯云 `RecognizeTableAccurateOCR` 按页返回单元格、行列索引和坐标。腾讯云表格 Provider 复用 `OCR_EXTERNAL_CONTENT_AUTHORIZED` 与腾讯云凭证，未授权时关闭式失败，不回退本地模型；字段归一化、证据校验和导出仍由 `StructuredExtractionService` 完成。

升级到结构化解析版本后，在仓库根目录执行：

```bash
/opt/homebrew/anaconda3/envs/py311/bin/python -m alembic -c apps/api/alembic.ini upgrade head
```

分类 LLM 判定由 `LLM_CLASSIFICATION_MODE` 单独控制：

```text
rule_only：默认值，只使用 taxonomy 候选召回和规则建议。
hybrid：LLM 只能从候选 category_id 中选择 0~3 个分类。
review_only：仅当规则结果为“其他”、低置信度或需要复核时调用 LLM。
```

如果需要允许 LLM 自由生成分类路径，必须同时设置：

```text
LLM_CLASSIFICATION_MODE=hybrid
LLM_CLASSIFICATION_ALLOW_FREE_PATHS=true
```

自由生成的分类路径不会自动进入正式 taxonomy，也不会写入正式 `document_categories`。系统会把它保存为 `source=llm_free_path`、`status=NEEDS_REVIEW` 的建议，等待人工确认、纠正或后续维护 taxonomy v2。

2026-06-25 已完成真实模型 smoke test：临时启用 `LLM_ENABLED=true` 后，`MiniMax-M3` 可完成“总结我刚才上传的文件”请求，AgentRun 返回 `COMPLETED`，ToolInvocation 为 `read-document-insights`，且 `graph_state_json.user_intent_plan` 已写入。

## 4.2 证据状态旁观评估（2026-10-28）

2026-10-29独立测试请优先使用[专用env与新库流程](evidence-evaluation-test/standalone.md)：`runtime/evidence-test/.env`由`scripts/run_evidence_test.py`隔离加载；新库须先由管理员创建，再执行启动器的`migrate`建表。以下source覆盖方式保留为旧用法，不与独立启动器混用。
2026-10-30测试env单独设置 `EVIDENCE_EVALUATION_TIMEOUT_SECONDS=60`，应用默认仍为20秒。
回答按局部原文校验否定关系，拒绝原因写入 `evidence_answer.claims_validated`；全部被拒时与格式修复共用
既有的一次修复预算，仍受总调用/输入限制。修改后重启API和analysis；详见[修复与文件清单](2026-10-30-evaluation-timeout-and-answer-support-fix.md)。

真实验收按[自己上传文件的完整测试步骤](evidence-evaluation-test/real-files.md)执行：提供不含密钥的覆盖配置、Jieba准备要求、API/worker启动和日志核对方法，不替换根`.env`，不使用合成文件作为验收输入。

完整实现与新增文件见[证据评估器 MVP](2026-10-28-evidence-evaluator-mvp.md)，
结果及限制见[验证报告](2026-10-28-evidence-evaluator-validation.md)。本功能无数据库迁移。

默认 `EVIDENCE_EVALUATION_MODE=off`。在部署 `.env` 设置 `shadow` 并重启 API；
如果证据回答由 AGENT worker 执行，也重启该 worker。shadow 在证据包建立后、生成答案前，
只读检查 MISSING、CONFLICT、OUTDATED 并记录诊断，失败不阻断原回答。
语义检查还需原有 `LLM_ENABLED=true` 与模型连接配置；LLM 关闭时仅核对技术版本，语义为 NOT_EVALUATED。
Shadow 默认只记录诊断。显式设置 `EVIDENCE_ANSWER_REQUIREMENT_REPORT_ENABLED=true` 后，
普通证据回答会记录逐项状态，并在聊天中列出本次证据确认缺失的要点。
设置后重启 API 和执行聊天的 Agent worker。详见[逐项证据验收](evidence-evaluation-test/evidence-requirement-reporting.md)。

在已有完整真实开发结果时，可按[Harness 自主实验](evidence-evaluation-test/harness-autonomous-runtime-evolution.md)
启动运行代码候选的自动迭代。真实聊天、建议和总耗时各有预算，封存结果可以离线复核。

可用 `harness chat-e2e-replay-failure` 回放一条已封存的开发题首轮规划故障。命令需要独立测试库和原文件版本，两组共用只读快照，零模型调用。[操作步骤](evidence-evaluation-test/harness-next-evolution-plan.md#首次同一故障回放)

可用 `harness chat-e2e-replay-improve` 读取回放报告并预检。加 `--live` 才请求一次建议器，自动在两道开发题上验证候选补搜。[测试命令](evidence-evaluation-test/harness-next-evolution-plan.md#让-harness-读回放并提一个新方案)
例如 `--max-rounds 1 --max-advisor-requests 3` 允许最多三次建议请求，用于获得一份可复测的候选。被拒的提案留在该轮的 `proposal-rejections/`。
加 `--compact-feedback` 时，建议器每题只看最近退步、未解决的问题和一条诊断。预检会报告缩减后的反馈题数和输入字符量。
精简模式还会附最近实际验证的候选、已发现的改法与相关反例。重复提案会在同一轮返回已试记录并消耗一次建议请求，不启动重复聊天。

```dotenv
EVIDENCE_EVALUATION_MODE=shadow
EVIDENCE_EVALUATION_TIMEOUT_SECONDS=20
EVIDENCE_EVALUATION_MAX_INPUT_CHARS=48000
EVIDENCE_EVALUATION_MAX_CALLS=3
EVIDENCE_EVALUATION_MAX_OUTPUT_TOKENS=3000
```

启用会增加同步延迟和模型调用费用。默认每次评估最多三次模型调用、每次20秒超时、无额外重试。
输入超限时分批；跨批冲突未比较、截断、时间意图不明或版本不可核验时明确记录 PARTIAL，
不能解释为证据齐全。FIELD_TABLE最多八个字段，更多字段语义 NOT_EVALUATED。
回退只需改为 `off` 并重启对应进程，不改变文件、索引或历史答案。

日志仍在 `LOG_DIR/file-agent-YYYY-MM-DD.log`，筛选 `evidence_evaluation.shadow`。
查看 `issue_types`、`issues`中的引用ID及固定原因码、`version_status`、`semantic_status`、
`error_codes`、`limitation_codes`、`duration_ms`、`llm_calls`和token统计。
评估失败还会记录 `error_details`：`category`、`stage`、`exception_type`、`http_status` 和固定中文 `message`。
网络、超时、额度、认证、限流、格式与schema错误分开；HTTP状态不可取得时为null，不猜测为200。
字段、类别表和文件清单见[评估失败诊断](2026-10-29-evidence-evaluation-error-diagnostics.md)。
重启API及执行问答的analysis worker后，新请求才会生成这些字段；历史日志不补写。

评估JSON客户端还记录 `evidence_evaluation.llm_response_shape`，包括外层/choices/message/content类型、
空值状态、字符数、思考内容长度、finish_reason、是否长度结束及JSON顶层类型。
格式失败时同样附到 `error_details[].response_shape`，中文summary指出具体形态；不记录正文或思考文字。
重启后可用 `rg --no-ignore -n 'evidence_evaluation\.(llm_response_shape|shadow)' runtime/evidence-test/logs/` 查看。
字段、示例和文件清单见[返回形态诊断](2026-10-30-model-response-shape-diagnostics.md)。

显式来源问答还会在检索前核对来源时间与必需精确短语。参数越界时记录
`agent.planning.source_scope_rejected`，Legacy 最多增加一次来源参数纠错；仍失败才用既有只读来源兜底。
这不是语义评估重试，也不授予跨文件检索或文件写权限。重启API和analysis后生效。
原因码、成本边界、验证及文件清单见[显式来源检索修复](2026-10-30-source-scope-grounding-fix.md)。
`token_usage_complete=false`表示成本统计不完整；日志不含问题、引用正文或模型自由回复。

仓库根目录执行离线回放，无需模型或数据库：

```bash
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
  -m app.scripts.evaluate_evidence --mode replay --output /tmp/evidence-replay.json
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
  -m app.scripts.evaluate_evidence --mode rules --output /tmp/evidence-rules.json
```

`--mode live` 会额外调用配置模型并计费；先确认LLM外发配置，合成样本标签应由业务人员独立复核。
真实模型只接收问题、字段和证据，不接收预期标签。回放指标不代表真实模型准确率。

本功能回归测试（全部用 Fake，数据库仅配置占位值；测试使用隔离数据库）：

```bash
cd apps/api
DATABASE_URL=postgresql://test:test@localhost/test \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m pytest \
  app/tests/test_evidence_evaluation.py app/tests/test_evidence_evaluation_integration.py \
  app/tests/test_evidence_answer.py app/tests/test_llm_client.py app/tests/test_config.py \
  app/tests/test_retrieval_readiness.py app/tests/test_retrieval_statement_timeout.py -q
```

## 5. 启动前端服务

首次启动前安装依赖：

```bash
cd apps/web
npm install
```

启动前端开发服务：

```bash
npm run dev
```

前端地址：

```text
http://127.0.0.1:5173
```

Vite 开发端口已固定为 `5173`，不会自动切换到其他端口。如果该端口被占用，请先停止占用进程；确实需要改端口时，必须同步更新 Vite 配置、`VITE_API_BASE_URL` 和后端 CORS 白名单。

前端当前能力：

```text
注册用户
登录用户
保存 access_token 到 localStorage
启动时调用 /api/auth/me 校验登录态
进入 /chat
选择文件并上传到 /api/files/upload
上传后自动执行 deterministic ingest：去重、基础分类、关键词提取
展示已上传文件名、大小、处理状态和去重结果
发送前可删除上传文件，并同步删除后端文件
发送一条消息到 AgentRun
发送消息时携带真实 document_id
发送后附件进入对话并锁定，不再允许删除
展示普通用户任务状态、逐文件整理回执和必要确认，不展示 AgentRun、intent、Skill 或 Tool 内部载荷
退出登录
```

默认 API 地址：

```text
http://127.0.0.1:8000/api
```

如需改后端地址，可设置：

```bash
VITE_API_BASE_URL=http://127.0.0.1:8000/api npm run dev
```

## 6. 当前可用接口

健康检查：

```bash
curl http://127.0.0.1:8000/api/health
```

期望返回：

```json
{
  "status": "ok",
  "knowledge_graph": {
    "status": "disabled",
    "reason": "GRAPH_DISABLED",
    "graphrag_package": "not_installed"
  }
}
```

查看 MVP Tool 白名单：

```bash
curl http://127.0.0.1:8000/api/agent/tools \
  -H 'Authorization: Bearer <ops-or-admin-access-token>'
```

Tool 白名单和 AgentRun/ToolInvocation 详情属于内部审计信息，仅 `ops`、`admin` 可访问；普通用户通过
消息接口的 `task_result` 查看整理结果。

注册用户：

```bash
curl -X POST http://127.0.0.1:8000/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"username":"zhangsan","password":"password123","display_name":"张三","email":"zhangsan@example.com"}'
```

登录并获取 token：

```bash
curl -X POST http://127.0.0.1:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"zhangsan","password":"password123"}'
```

查看当前用户：

```bash
curl http://127.0.0.1:8000/api/auth/me \
  -H 'Authorization: Bearer <access_token>'
```

上传文件并获取 `document_id`：

```bash
curl -X POST http://127.0.0.1:8000/api/files/upload \
  -H 'Authorization: Bearer <access_token>' \
  -F 'file=@/path/to/file.pdf'
```

删除尚未进入对话的上传文件：

```bash
curl -X DELETE http://127.0.0.1:8000/api/files/<document_id> \
  -H 'Authorization: Bearer <access_token>'
```

读取附件原始内容，用于前端点击附件后预览或下载：

```bash
curl -X GET http://127.0.0.1:8000/api/files/<document_id>/content \
  -H 'Authorization: Bearer <access_token>' \
  --output downloaded-file
```

发送用户消息并启动一次持久化 LangGraph AgentRun：

```bash
curl -X POST http://127.0.0.1:8000/api/conversations/conv-1/messages \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer <access_token>' \
  -d '{"content":"帮我读取并分类这批文件","attachments":[{"document_id":"doc-1"}]}'
```

读取会话详情，用于前端刷新后恢复历史消息、附件和 AgentRun 回复：

```bash
curl -X GET http://127.0.0.1:8000/api/conversations/conv-1 \
  -H 'Authorization: Bearer <access_token>'
```

当前期望行为：

```text
message.role = user
message.user_id = 当前登录用户 id
agent_run.status = COMPLETED
agent_run.intent = CLASSIFY_FILES
agent_run.user_id = 当前登录用户 id
tool_invocations = 每个附件各 1 次 extract-document-text
分类依据 = document_pages 中的完整正文，不使用 300 字 text_preview
```

如果 `LLM_ENABLED=true` 且用户需求是总结或查看已上传文件基础信息，当前期望行为：

```text
agent_run.intent = SUMMARIZE_DOCUMENTS 或模型识别出的结构化 intent
selected_skills = llm-understanding, document-insight-read
tool_invocations = read-document-insights
graph_state_json.user_intent_plan = LLM 返回的结构化意图
```

如果用户需求是读取正文、解析 PDF/Excel 内容或 OCR 图片，当前期望行为：

```text
LLM_ENABLED=true 时：agent_run.intent = EXTRACT_DOCUMENT_TEXT 或模型识别出的结构化 intent
deterministic 模式下用户明确说“读取/解析/正文/内容/OCR”时：agent_run.intent = EXTRACT_DOCUMENT_TEXT
“读取并分类 / 解析并归类”等组合意图优先按正文读取处理，分类作为 document_results 的输出要求
LLM 模式 selected_skills = llm-understanding, document-text-extract
deterministic 模式 selected_skills = chat-intake, document-text-extract, document-classification, change-report
tool_invocations = 每个附件各 1 次 extract-document-text
tool_invocations.status = Tool 输出 ok=false 或 status=FAILED 时记为 FAILED
document_extraction_runs 默认复用同一文件最近一次成功解析结果；用户明确说“重新解析 / 重新读取 / 重新处理 / 重跑”时才新建解析运行
document_pages 只在首次成功解析或强制重处理时写入；默认复用不会重复写页
graph_state_json.document_results 写入逐文件解析状态、字符数、分类建议、evidence_items、错误
document_classification_runs / document_category_suggestions 写入本次 AgentRun 的结构化分类建议和 evidence_items
change_sets / change_items 写入本次处理明细和 evidence_items；复用时记录 TEXT_REUSED、DOCUMENT_PAGES_REUSED、CATEGORY_SUGGESTION_REUSED
final_response = 已处理 N 个文件，并逐文件返回解析状态、多个分类建议、置信度、页码/Sheet 和原文 quote。
```

当前运行时分类统一使用项目内生成后的 JSON 分类配置：

```text
apps/api/app/modules/classification/taxonomies/unified_school_file_classification.json
```

该配置由预置 `school_file_classification.json` 与受管目录清洗快照共同生成。当前 taxonomy version 为 `2026-08-v3`，已依次合并 2026-07-15 记录快照、2026-07-18 挂载卷实时快照，并为全部 58 个候选分类补齐安全 `organization_path`。`DocumentClassificationService` 对上传文件和受管文件始终加载这一套分类，不再因为存在 `PATH_AS_CATEGORY` 根而切换为 `managed_global_categories`。目录中的 `CATEGORY`、`DEPARTMENT` 只增强已有稳定分类 ID 的别名和正向信号；年份、临时目录和集合目录不会成为业务分类。分类 matcher 会基于分类名、别名、正向信号、负向信号和一级域上下文生成 Top N 候选；`match_document_text` 仍作为 rule-only 兼容入口，最多保留前 5 个分类建议。对话链路通过 `DocumentClassificationService` 从 `document_pages.text_content` 读取完整正文，Graph 不直接读取全文或调用底层 matcher。分类建议会同时保存在本次 AgentRun 的 `graph_state_json.document_results`、用户回执、`document_classification_runs` 和 `document_category_suggestions` 中。

如需从 Excel 重新生成分类 JSON，可执行：

```bash
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python scripts/convert_taxonomy_excel.py \
  --file "/path/to/文件归类(1).xlsx" \
  --sheet Sheet2 \
  --output apps/api/app/modules/classification/taxonomies/school_file_classification.json
```

预置分类或受管目录快照更新后，生成下一版统一 taxonomy：

```bash
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python scripts/build_unified_taxonomy.py \
  --base apps/api/app/modules/classification/taxonomies/school_file_classification.json \
  --inventory rules/classification-source-inventory/managed-downloads-2026-07-v1.json \
  --inventory rules/classification-source-inventory/managed-downloads-2026-07-v2.json \
  --output apps/api/app/modules/classification/taxonomies/unified_school_file_classification.json \
  --version 2026-08-v3
```

`--inventory` 可以重复传入，构建器按参数顺序增量合并并自动去重。生成新版本时保留历史快照参数，再在末尾追加新快照，禁止直接把 `UNKNOWN`、`TEMPORARY`、`COLLECTION` 或年份目录提升为业务分类。

当前新增文件解析 Tool：

```text
read-original-file：读取当前用户上传原始文件的安全元信息，不返回本地路径或二进制内容
extract-document-text：解析 txt/md/csv/xls/xlsx/doc/docx/pdf/image，并将文本写入 document_pages；旧版 `.doc/.xls` 先通过 LibreOffice 隔离转换并发布为版本级持久化派生件，再由对应解析器读取，不覆盖原件
```

旧版 `.doc` 使用“持久派生件”链路：首次读取时通过 LibreOffice Headless 转换为 `.docx`，保存到
`FILE_STORAGE_ROOT/derivatives/office/` 并登记到 `document_artifacts`。后续解析、Docling、分类、摘要、
问答和重命名字段提取复用同一派生件；原始下载与真实改名仍操作 `.doc` 原件。用户说“重新解析”时
复用有效派生件，只重建解析结果；说“重新转换”时才同时绕过派生件缓存。

旧版 `.xls` 使用同一 LibreOffice 安全边界：输入副本、输出目录和 LibreOffice profile 相互隔离，输出
必须通过 OOXML 和 openpyxl 双重校验后，原子发布到 `FILE_STORAGE_ROOT/derivatives/office/`，并以
`CONVERTED_XLSX` 关联当前 `DocumentVersion`。正文抽取、Profile、统计分析和公式校验复用同一派生件；
派生件不是新上传原件，原 `.xls` 字节始终不变。

配置：

```dotenv
LEGACY_OFFICE_CONVERSION_ENABLED=true
LEGACY_OFFICE_CONVERTER=libreoffice
LIBREOFFICE_EXECUTABLE=
LEGACY_OFFICE_CONVERSION_TIMEOUT_SECONDS=90
LEGACY_OFFICE_MAX_FILE_SIZE_MB=100
LEGACY_OFFICE_DERIVATIVE_DIR=derivatives/office
```

LibreOffice 安装与路径：

```text
Windows: 安装 LibreOffice 64 位版，优先使用
         C:\Program Files\LibreOffice\program\soffice.com
macOS:   安装 LibreOffice.app，默认发现
         /Applications/LibreOffice.app/Contents/MacOS/soffice
Linux:   使用系统包管理器安装 libreoffice，默认发现 /usr/bin/soffice
```

`LIBREOFFICE_EXECUTABLE` 留空时按“PATH -> 平台默认目录”查找。Windows 优先 `soffice.com`，便于获得
可靠退出码；路径包含空格无需手工加引号。LibreOffice 暂时不可用时，系统仍可复用同规则且通过完整
校验的历史派生件；必须新转换却不可用时，`.doc` 可按既有规则受控降级，`.xls` 返回结构化失败，不能
用文件名或其他库冒充完整正文解析，也不会覆盖原件。

PDF、Excel、doc/docx 和图片 OCR 依赖：

```text
PyMuPDF
openpyxl
python-docx
Pillow
paddleocr
textutil 或 LibreOffice
LibreOffice（旧版 .doc 和 .xls 转换所需；.xls 不再使用 xlrd）
```

图片 OCR 和扫描 PDF OCR 默认使用腾讯云通用文字识别 Provider；未授权、密钥不完整或腾讯云不可用时返回结构化错误，不会绕过配置外发。旧版 `.doc` 优先使用 LibreOffice 生成持久化 `.docx` 派生件，失败后再使用现有纯文本回退；旧版 `.xls` 由 LibreOffice 生成持久化 `.xlsx` 派生件后交给 openpyxl，并由各表格 Tool 复用。如果缺少依赖、没有可复用派生件或转换失败，Tool 会返回结构化错误，不会读取任意路径。

当前对话触发解析已支持多个附件顺序执行。单个文件 Tool 异常会记录为该文件的失败 `document_results.errors`，后续文件继续处理；并发执行、LangGraph map/reduce、步骤级重试和恢复后续单独实现。

查询 AgentRun：

```bash
curl http://127.0.0.1:8000/api/agent-runs/<agent_run_id> \
  -H 'Authorization: Bearer <ops-or-admin-access-token>'
```

查询 Tool 调用：

```bash
curl http://127.0.0.1:8000/api/agent-runs/<agent_run_id>/tool-invocations \
  -H 'Authorization: Bearer <ops-or-admin-access-token>'
```

非法附件示例：

```bash
curl -X POST http://127.0.0.1:8000/api/conversations/conv-1/messages \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer <access_token>' \
  -d '{"content":"帮我读取文件","attachments":[{"filename":"bad.pdf"}]}'
```

当前期望返回 HTTP `422`，因为附件缺少 `document_id`。

## 7. 工作副本重命名执行器

受管原始目录只负责保存不可变原始文件。用户对附件或受管目录提出重命名请求时，后端先把确定范围映射为活动工作副本，再生成 `RENAME_WORKING_COPIES` OperationPlan。未完成异步导入时返回 `WAITING_FOR_ASYNC_JOB`，不得改动上传暂存或受管原始文件。

命名字段解析仍使用：

```text
FILE_RENAME_PARSE_MODE=hybrid
FILE_RENAME_MAX_BATCH_SIZE=20
FILE_RENAME_EXECUTION_TIMEOUT_SECONDS=60
```

`FILE_RENAME_PARSE_MODE` 控制命名字段的解析来源，与执行器配置相互独立：

- `hybrid`：Docling 与原生解析器生成候选并逐字段仲裁，默认用于生产。
- `native`：只使用原生解析器，Docling 质量异常时用于紧急回退。
- `docling`：只使用 Docling，主要用于对比测试和问题定位；Docling 不可用时仍安全回退原生解析。

`FILE_RENAME_EXECUTOR`、F2 和旧 Native 受管文件执行器属于历史兼容代码，当前 Agent Runtime 不再创建或确认 `RENAME_FILES` / `RENAME_UPLOADED_FILES`。即使 `.env` 保留旧配置，也不能绕过工作副本白名单。

工作副本执行前必须同时校验计划中的当前相对路径、`DocumentVersion` 和内容 SHA-256。重命名和移动不创建新版本，但会写入 `WorkingCopyPathRecord`、ChangeSet、ChangeItem 和逐文件回执。计划创建时记录为 `PLANNED`，执行时推进到 `RUNNING`，最终为 `COMPLETED`、`FAILED` 或 `STALE`。

可通过以下 API 创建或查询工作副本路径计划：

```text
POST /api/operations/plans
GET  /api/operations/plans/{plan_id}
POST /api/operations/plans/{plan_id}/confirm
```

自动提取缺少年份或正文标题时，该工作副本只返回 `NEEDS_REVIEW`，不会进入执行计划。旧的
`file_rename_review_items -> RENAME_FILES` 即时更正链路已经退役；人工指定名称也必须携带稳定
`working_copy_id` 创建新的 `RENAME_WORKING_COPIES` 计划，不能复用历史待复核项直接改文件。

自动生成建议发生目标冲突时，不得自动分配 `_第二版`，也不得覆盖已有工作副本。系统先保留新文件的
原上传文件名，并通过普通用户回执询问：同时保留、保留已有、替换现有工作副本或删除现有工作副本。
只有用户明确选择“同时保留”后，后续确认流程才可以固化稳定版本后缀；替换或删除只能针对活动工作
副本生成 OperationPlan，不得修改不可变受管原件。

旧版 `.xls` 不使用 `xlrd`。LibreOffice 转换或表格正文解析失败时，如果文件名同时包含可验证年份和
可清理标题，重命名服务仍可使用表格文件名回退生成待确认建议，并继续保留失败的 ExtractionRun。
文件名回退只适用于 `.xls/.xlsx/.xlsm/.csv/.tsv`，可清理前导“附件”、括号日期、末尾提交单位加
八位日期、`new` 标记和“摸底统计表”中的“摸底”。该回退不能伪造正文证据，也不能用于分类结论。

历史 F2/Native 原地重命名测试不属于当前工作副本验收范围；不得通过启用集成测试把旧执行器重新接回生产确认入口。

### 7.1 上传附件工作副本重命名

聊天消息携带上传附件并要求重命名时，Planner 会把后端已解析的 `document_ids` 交给
`generate-rename-suggestions`。Tool 沿 `DocumentVersion -> UploadArchiveRecord -> ManagedFile -> WorkingCopy`
解析活动工作副本，并生成 `RENAME_WORKING_COPIES` OperationPlan。确认前不会修改文件；确认后只更新工作副本路径、工作副本 Document 展示名和同一版本的存储路径。

文件物理位置始终位于：

```text
WORKING_COPY_STORAGE_ROOT/<working_root_relative_path>/<new_basename>
```

目标目录和路径完全由后端计算，OperationPlan 的重命名输入只接受 basename 和稳定 `working_copy_id`。
当前阶段不根据分类选择目录。受管原始文件、上传暂存文件和内容版本均保持不变；成功和失败都写入
`confirmed-file-action` ToolInvocation、ChangeSet、工作副本路径记录和逐文件结果。

每次上传都创建独立的上传 Document 和暂存对象。删除尚未发送到消息的上传仅取消该上传生命周期并异步清理暂存文件；发现重复候选时，由用户逐文件选择继续上传、使用同工作区已有文件或取消上传。未经确认不得自动合并、覆盖或删除原始文件。

## 8. Neo4j 图谱增强分类

图谱分类和图向量默认以 Shadow 模式开启。PostgreSQL、taxonomy v2、分类反馈和受管目录扫描结果仍是事实源；Neo4j 只保存
可重建分类层级、目录角色、可信或弱分类关系及文档级聚合向量。全文和分块正文不会写入 Neo4j。
连接、依赖或本地模型不完整时服务显示 `DEGRADED` 并继续使用基础分类和 Jieba/GIN 检索。

本地或非 Docker 环境安装可选依赖：

```bash
/opt/homebrew/anaconda3/envs/py311/bin/python -m pip install -r requirements-graph.txt
```

Windows 11 全功能 CPU 生产部署使用 `deploy/docker-compose.production.yml`，该 Compose 已安装图谱依赖、
预下载 384 维本地 embedding 模型，并启动 Neo4j 5.26 Community 和独立 `graph-worker`。其他部署形态仍可
使用独立 Neo4j 主机。连接配置：

```text
GRAPH_CLASSIFICATION_ENABLED=true
NEO4J_URI=bolt://127.0.0.1:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=<password>
NEO4J_DATABASE=neo4j
NEO4J_QUERY_TIMEOUT_SECONDS=3
NEO4J_SYNC_ENABLED=true
GRAPH_CLASSIFICATION_MAX_HOPS=1
GRAPH_CLASSIFICATION_TOP_K=8
GRAPH_CLASSIFICATION_MODE=shadow
GRAPH_EMBEDDING_ENABLED=true
GRAPH_EMBEDDING_PROVIDER=local
GRAPH_EMBEDDING_MODEL_PATH=/absolute/path/to/local/model
GRAPH_EMBEDDING_MODEL_NAME=<model-name>
GRAPH_EMBEDDING_VERSION=document-semantic-v1
GRAPH_EMBEDDING_DIMENSION=384
GRAPH_VECTOR_INDEX_NAME=document_version_embedding_v1
GRAPH_VECTOR_TOP_K=12
GRAPH_VECTOR_MIN_SCORE=0.0
GRAPH_PROJECTION_WORKER_ENABLED=true
GRAPH_FEEDBACK_COLLECTION_ENABLED=true
GRAPH_CLASSIFICATION_ROLLOUT_PERCENT=10
GRAPH_FEEDBACK_EVAL_MIN_SAMPLES=100
MANAGED_PATH_CLASSIFICATION_PROFILE_DIR=./rules/managed-root-classification
MANAGED_PATH_DEFAULT_MODE=NONE
MANAGED_PATH_VECTOR_PILOT_LIMIT=1000
MANAGED_FILE_CLASSIFICATION_SYNC_LIMIT=20
MANAGED_FILE_CLASSIFICATION_BATCH_SIZE=20
MATERIALIZE_ALL_MANAGED_FILES=true
MATERIALIZE_WORKING_COPY_BACKGROUND_PRIORITY=100
MATERIALIZE_RELEVANT_FILES_AFTER_RESPONSE=true
MATERIALIZE_WORKING_COPY_PRIORITY=20
```

受管目录文件分类不超过 `MANAGED_FILE_CLASSIFICATION_SYNC_LIMIT` 时在当前 AgentRun
内同步完成；超过阈值时创建 `CLASSIFY_MANAGED_FILES` 文件系统任务。部署环境必须同时运行
filesystem worker：

```bash
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
  -m app.modules.managed_files.worker
```

三层文件生命周期上线后，生产环境应拆分队列，避免归档或导入占满普通任务资源：

生产 Compose 默认读取 `SOURCE_ANALYSIS_WORKER_REPLICAS=2`，启动两个
`SOURCE_ANALYSIS,ANALYSIS` 副本。副本通过 Docker hostname 形成唯一 `lease_owner`；PostgreSQL
`SKIP LOCKED` 保证同一任务只被一个副本领取。`MANAGED_SOURCE_LIBREOFFICE_CONCURRENCY=1` 是所有
副本合计的旧版 `.doc/.xls` 转换上限，由 PostgreSQL advisory lock 强制执行；普通 PDF、DOCX、XLSX、
TXT 等不经过该锁，可以由两个副本并行处理。该改造没有数据库结构变化，不需要新增迁移。

服务器代码镜像更新后执行并核对：

```powershell
$Env = "E:\file-agent\deploy\.env"
$Compose = "E:\file-agent\deploy\docker-compose.production.yml"
docker compose --env-file $Env -f $Compose up -d --no-build source-analysis-worker
docker compose --env-file $Env -f $Compose ps source-analysis-worker
docker compose --env-file $Env -f $Compose logs --tail 40 source-analysis-worker
```

预期出现 `file-agent-source-analysis-worker-1` 和 `file-agent-source-analysis-worker-2`，启动日志中的
`worker_id` 也应各不相同。若服务器资源压力明显，可受控缩回一个副本：

```powershell
docker compose --env-file $Env -f $Compose up -d --no-build --scale source-analysis-worker=1 source-analysis-worker
```

Windows CMD 开发环境可以直接运行 `scripts\start-file-agent-workers.cmd`。脚本会先执行同步预检：
读取项目根 `.env`，用当前机器的 `MANAGED_ROOT_*` 更新数据库中的运行时目录路径，真实打开每个目录
验证可读性，并停用旧版本误登记的 `scan_batch_size` 等伪目录。只有预检成功后，才会以独立窗口启动
scheduler 和五个合并后的 worker：`RECONCILE,SCAN`，
`DUPLICATE_CHECK,ARCHIVE,FILE_OPERATION,MATERIALIZE,IMPORT`，`SOURCE_ANALYSIS,ANALYSIS`，
`STRUCTURED_EXTRACTION` 和 `GRAPH`。它适合本地开发
与烟测；生产环境仍可按以下命令基于容量分别部署更多 worker。

WorkBuddy/MCP 固定批次上传后的 `ANALYZE_DOCUMENT_VERSION` 使用优先级 20；普通受管目录
`SOURCE_ANALYSIS` 后台任务保持优先级 100，用户即时检索依赖仍为 10。两类分析仍由原
`SOURCE_ANALYSIS,ANALYSIS` worker 消费，不新增队列、worker 或数据库迁移。已有批次的分析任务
如果仍为 `PENDING` 且尚未尝试，下一次 `batch_get` 会按冻结批次 ID 与条目 ID 校验后幂等提升；
`RUNNING`、`FAILED` 和带重试退避的任务不会被改动。升级时必须先让正在执行的旧分析任务安全结束，
关闭旧版 worker 窗口，再按下方脚本启动当前版本 worker，并重启 API；仅重启 WorkBuddy 或重新安装
插件不会更新后端调度。不要重新上传同一附件来催促旧批次，应继续查询原批次。

Windows 必须从本机仓库根目录使用 Windows 路径执行，例如：

```cmd
cd /d E:\PycharmProject\file-agent
set "FILE_AGENT_PYTHON=D:\anaconda\envs\myenv\python.exe"
scripts\start-file-agent-workers.cmd
```

不能在 Windows CMD 中执行 macOS 的 `/Users/.../scripts/start-file-agent-workers.cmd`。如果预检返回
`MANAGED_ROOT_NOT_FOUND`，应修正 Windows 项目根 `.env` 对应目录；只有
`MANAGED_ROOT_PERMISSION_DENIED` 才表示当前 Windows 账户确实无目录枚举权限。预检失败会在创建任何
子进程前退出，不能通过管理员启动或跳过预检掩盖错误配置。程序只从当前仓库根及其上级查找 `.env`，
不会读取 Downloads 中的同名文件。

当 PostgreSQL 开发数据库在 macOS 和 Windows 间复用、但
`WORKING_COPY_STORAGE_ROOT=./storage/working-copies` 是各自本地目录时，数据库可能已有 WorkingCopy
记录而当前机器缺少物理文件。扫描 worker 会识别该不一致并重新激活原 IMPORT 任务；生命周期 worker
在原件哈希仍与已导入版本一致时重新物化同一相对路径。它不会创建第二条 WorkingCopy，不会覆盖内容
不同的已有文件，也不会自动恢复用户已移入回收站的副本。

```bash
PYTHONPATH=apps/api FILESYSTEM_WORKER_ID=lifecycle-1 \
  FILESYSTEM_WORKER_QUEUES=DUPLICATE_CHECK,ARCHIVE,FILE_OPERATION,MATERIALIZE,IMPORT \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker

PYTHONPATH=apps/api FILESYSTEM_WORKER_ID=source-analysis-1 \
  FILESYSTEM_WORKER_QUEUES=SOURCE_ANALYSIS,ANALYSIS,AGENT \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker

PYTHONPATH=apps/api FILESYSTEM_WORKER_ID=structured-extraction-1 \
  FILESYSTEM_WORKER_QUEUES=STRUCTURED_EXTRACTION \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker

PYTHONPATH=apps/api FILESYSTEM_WORKER_ID=graph-1 \
  FILESYSTEM_WORKER_QUEUES=GRAPH \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker

PYTHONPATH=apps/api FILESYSTEM_WORKER_ID=reconcile-scan-1 \
  FILESYSTEM_WORKER_QUEUES=RECONCILE,SCAN \
  /opt/homebrew/anaconda3/envs/py311/bin/python -m app.modules.managed_files.worker

PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
  -m app.modules.file_lifecycle.scheduler

PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
  -m app.modules.file_lifecycle.watcher
```

`STRUCTURED_EXTRACTION` worker 同时消费累计目标表的 `STRUCTURED_DATASET_TARGET_PREPARE` 任务。
启用 WorkBuddy `.xls` 目标表格式提升时必须保持该 worker 运行；API 只返回 HTTP 202 和任务 ID，
不会在请求线程中启动 LibreOffice。

API 启动钩子、scheduler 和 watcher 都只创建 `filesystem_jobs`。实际 SHA-256 查重、归档、扫描、源侧分析、后台物化、布局修复和暂存清理由 worker 完成。受管目录扫描对新增文件不再预先完整哈希；每批立即创建 `SOURCE_ANALYSIS` 任务，源侧分析完成后即可通过摘要和正文索引检索、回答，并自动创建低优先级 `MATERIALIZE_WORKING_COPY`，逐步把全部受管文件同步到共享工作目录。全量同步未完成期间，检索同时覆盖活动工作副本和未物化但已分析的源文件；用户查询、阅读或选择到的最终相关源文件会复用同一幂等任务并提升优先级，回答不等待物理复制。物化复用源侧页面和索引，不重复 LibreOffice 转换；上传归档的即时副本仍由 `IMPORT` 兼容处理。尚未完成源侧分析的文件只能参与元数据候选，涉及正文或总结时必须先完成分析，不能编造内容结论。`REPAIR_WORKING_COPY_LAYOUT` 会先把旧根前缀以及历史“待整理/待确认”路径迁到 `shared/<root_key>/<源相对路径>`，并写入 `SYSTEM_LAYOUT_REPAIR` 路径记录。GRAPH worker 完成一次性 Neo4j bootstrap 和正式分类 Outbox 增量投影，API 重启不再同步执行 `sync_all()`。任务通过租约和幂等键恢复，每个任务最多尝试三次；达到上限后保持 `FAILED`。ops/admin 可在 `/admin/failed-files` 查看失败文件，状态接口为：

周期性受管目录协调采用递增的 `scan_generation`：同一根已有 `PENDING/RUNNING` 扫描时复用活动任务；
上一代扫描已经 `COMPLETED` 或 `FAILED` 时创建新的扫描任务，历史终态不重置。这样管理员修复目录、
权限或 taxonomy 配置后，下一轮协调会自动恢复扫描，同时不会绕过单任务最大尝试次数或并发扫描同一目录。

部署本次全量同步逻辑后必须重启 API、scheduler、`RECONCILE,SCAN`、
`SOURCE_ANALYSIS,ANALYSIS` 和包含 `MATERIALIZE,IMPORT` 的生命周期 worker；只重启 API 会创建扫描任务，
但不会实际分析或复制文件。

本次布局修复没有新增数据库列或表，不需要新增 Alembic migration；更新代码后必须重启 scheduler、
`RECONCILE`、`IMPORT`、`ANALYSIS` 和 `GRAPH` worker。不要手工移动 `待整理`、`待确认` 或旧根目录，
也不要直接修改 `working_copy_roots.relative_storage_path`。迁移任务会同时移动物理文件并更新
`WorkingCopy`、当前 `DocumentVersion`、`FileObject` 和 `working_copy_path_records`。部署后可用以下
只读 SQL 核对任务与目标前缀：

```sql
SELECT job_type, status, result_json, error_message
FROM filesystem_jobs
WHERE job_type IN ('REPAIR_WORKING_COPY_LAYOUT', 'GRAPH_BOOTSTRAP_PROJECTION', 'PROJECT_GRAPH_OUTBOX')
ORDER BY created_at DESC;

SELECT root_key, relative_storage_path, status
FROM working_copy_roots
ORDER BY root_key;
```

共享根应统一为 `shared/<root_key>`；布局任务失败时保留原件不变，并应先根据任务事件修复工作副本目录
权限或未知占位文件，再由 ops/admin 显式重处理，不能直接删除冲突文件。

```text
GET /api/jobs/{job_id}
GET /api/jobs/{job_id}/events
GET /api/admin/failed-files
```

部署挂载必须保持以下权限边界：

- API、Agent Runtime 和普通 Tool 对受管原始目录只读，不能挂载 `MANAGED_ROOT_ARCHIVE_WRITE_PATH`。
- 归档 worker 可以使用 `MANAGED_ROOT_ARCHIVE_WRITE_PATH`，但只允许追加，不允许覆盖、改名、移动或删除已有原始文件。
- import worker 读取受管原始目录并写 `WORKING_COPY_STORAGE_ROOT`。
- 文件操作 worker 只写 `WORKING_COPY_STORAGE_ROOT` 和 `TRASH_STORAGE_ROOT`。
- `TRASH_AUTO_PURGE_ENABLED` 在 MVP 必须保持 `false`。

首次上线顺序必须是：执行 `python -m alembic -c apps/api/alembic.ini upgrade head` 并确认当前 head
至少为 `20260722_0001`，准备三个目录并校验权限，启动分队列 worker，再启动 scheduler/watcher，
最后启动 API。API 健康不代表首次全量导入已经完成，应通过 job 状态和事件确认。

worker 使用 `MANAGED_FILE_CLASSIFICATION_BATCH_SIZE` 分页读取文件，并隔离单文件失败。
普通用户可通过 `GET /api/filesystem-jobs/{job_id}` 查询自己创建的任务；任务完成后会回写
原 AgentRun、分类建议、ChangeSet 和逐文件回执，聊天页会自动轮询并刷新。

首次上线顺序：

1. 保持默认 `GRAPH_CLASSIFICATION_MODE=shadow` 发布 API；Shadow 结果不得改变用户可见分类。
2. 执行数据库迁移：`python -m alembic -c apps/api/alembic.ini upgrade head`。
3. 安装图谱依赖，准备本地 Embedding 模型并验证 Neo4j 网络连接。
4. 为需要弱标签治理的受管根创建 `rules/managed-root-classification/<root_key>.json`；没有 Profile 的弱标签目录保持 `UNKNOWN`。
5. 执行首次事实投影：

   ```bash
   PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
     -m app.modules.knowledge_graph.cli sync-all
   ```

6. 访问 `GET /api/health`，确认 `knowledge_graph.status=ok`、`graphrag_package=available` 和 `embedding_package=available`。
7. 确认 `GRAPH_CLASSIFICATION_ENABLED=true`、`GRAPH_EMBEDDING_ENABLED=true`、`GRAPH_CLASSIFICATION_MODE=shadow`，重启并完成分类 smoke test。
8. 分层生成首批最多 1,000 份文档向量：

   ```bash
   PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
     -m app.modules.knowledge_graph.cli sync-embeddings --limit 1000
   ```

9. Shadow 链路稳定后才设置 `GRAPH_CLASSIFICATION_MODE=enabled`；初始仅按 `GRAPH_CLASSIFICATION_ROLLOUT_PERCENT` 小范围展示建议。
10. 用户在分类证据展开区明确选择“正确、错误、更正”后，反馈写入 PostgreSQL；未操作不计样本。
11. 有效反馈达到 `GRAPH_FEEDBACK_EVAL_MIN_SAMPLES` 后冻结分层评测集，离线回放通过并人工批准后才能扩大范围。

分类反馈接口：

```text
POST /api/classification/suggestions/{suggestion_id}/feedback
GET  /api/classification/feedback/summary
```

`sync-all` 和 `sync-embeddings` 都会写入 `graph_projection_runs`。单文件向量失败不会阻塞同批其他文件；
相同 SHA-256、模型、版本和维度全部一致时复用已有向量。

如果 Neo4j 查询超时或不可用，分类服务会记录 `classification.graph_query.degraded`，并自动回退到现有
规则/LLM 分类，不中断上传、解析、OCR 和其他文件。立即回滚只需要：

```text
GRAPH_CLASSIFICATION_ENABLED=false
GRAPH_CLASSIFICATION_MODE=off
GRAPH_EMBEDDING_ENABLED=false
NEO4J_SYNC_ENABLED=false
```

第二版本仍不启用自动实体构图、自由 Cypher、Text2Cypher 或 GraphRAG 文件问答。`VectorCypherRetriever`
只使用后端固定遍历模板，普通用户响应不会暴露相似来源文件身份。

## 9. 正式上线范围、配置与 Adaptive Planner 灰度

本节定义当前版本可以对普通用户正式提供的功能、部署时应修改的配置，以及 Adaptive Planner 从
Shadow 到真实执行的反馈闭环。这里的“正式上线”指功能具备明确权限、审计、失败降级和人工处置路径，
不等同于把所有实验性开关同时设为 `enabled`。

### 9.1 可正式提供的用户能力

普通用户可以正式使用以下能力：

- 登录、聊天会话和带明确文字任务的附件上传。
- PDF、DOC、DOCX、XLS、XLSX、TXT、MD、CSV 与常见图片的上传、异步查重、归档、工作副本导入、
  解析、OCR、摘要、Chunk 和 Evidence 建立。
- 受管原始目录扫描、定时对账，以及部署了 watcher 后的近实时发现；所有普通读写对象均为工作副本，
  原件不被 Agent 修改。
- 基于 Jieba、PostgreSQL `simple` FTS/GIN 与 `pg_trgm` 的两阶段文件检索，并区分“已验证相关”与
  “可能相关”结果。
- 基于当前活动版本原文 Evidence 的文件解释、总结和问答；证据不足时明确说明不能得出结论。
- 多标签分类建议，以及用户对分类建议的接受、拒绝和更正。
- 工作副本的重命名、移动、移入回收站和恢复；高风险动作必须先创建并确认 OperationPlan，路径变化
  写入 `working_copy_path_records`。
- 管理员查看 AgentRun、ToolInvocation、ChangeSet、后台文件任务、失败任务和中文诊断时间线。

本次上线不得对外承诺以下能力：通用向量语义检索、图谱结果自动写入正式分类、自动永久删除、
自动创建或启用 Tool/Skill、以及默认向外部模型发送后台文件摘要。Neo4j 和 Adaptive Planner 可以按本节
灰度方式作为增强能力上线，但不能绕过原有的确定性检索、分类和确认边界。

### 9.2 生产配置文件与基础配置

Docker Compose 部署时，只创建并维护 `deploy/.env`：它由 `deploy/.env.production.example` 复制生成，
包含真实密码、受管目录和服务地址，绝不能提交 Git。直接在服务器运行 API 与 worker 时，使用仓库根
目录的 `.env`；根目录 `.env.example` 仅作字段模板，不填写真实值。

当前正式部署模板面向 Windows 11、6 核 CPU、32GB 内存，受管目录为 `E:/workdata`，并启用全部本地图片
结构化抽取能力。详细资源、模型固化、联网构建和离线导入步骤见
`docs/windows11-full-cpu-docker-deployment-plan.md` 与 `deploy/README.md`。

日常代码更新使用 `deploy/build-layered-images.ps1`。脚本在具名运行时基础镜像已存在时只重建代码层；
不要为普通源码变化传入 `-RebuildBase`。只有 Python 依赖、系统包或本地模型发生变化时才更新
`FILE_AGENT_BASE_IMAGE_TAG` 并重建基础镜像。

生产部署至少核对以下配置：

```env
CADDY_SITE_ADDRESS=你的正式域名
POSTGRES_PASSWORD=随机强密码
JWT_SECRET_KEY=随机强密钥

LLM_ENABLED=true
LLM_API_KEY=你的密钥
LLM_BASE_URL=你的兼容接口地址
LLM_CHAT_MODEL=你的模型名称
LLM_TIMEOUT_SECONDS=30

MANAGED_ROOT_WORKDATA=宿主机受管原始目录
MANAGED_ROOT_WORKDATA_DISPLAY_NAME=工作资料库
MANAGED_ROOT_WORKDATA_CLASSIFICATION_MODE=NONE
MANAGED_ROOT_VOLUME_MODE=ro

UPLOAD_MAX_SIZE=按网关和服务器容量设置
LOG_LEVEL=INFO
LOG_RETENTION_DAYS=7
```

以下安全默认值应保持不变：

```env
DOCUMENT_SUMMARY_PROVIDER=extractive
CLASSIFICATION_SUMMARY_PROVIDER=extractive
LLM_CLASSIFICATION_MODE=rule_only
LLM_CLASSIFICATION_ALLOW_FREE_PATHS=false
EMBEDDING_ENABLED=false
EMBEDDING_PROVIDER=disabled
```

生产 Compose 已将 Web API 固定为同域 `/api`。只有部署为前后端不同域名时，才需要额外修改前端
`VITE_API_BASE_URL` 和后端 CORS 白名单；这不是普通 `.env` 配置能够单独解决的问题。

首次发布或升级代码后，仍必须执行 Alembic migration 并按第 8 节启动 API、各队列 worker 和 scheduler。

### 9.3 Adaptive Planner 配置与灰度

首次生产发布保持 100% Shadow：

```env
ADAPTIVE_PLANNER_MODE=shadow
ADAPTIVE_PLANNER_ROLLOUT_PERCENT=0
ADAPTIVE_PLANNER_SHADOW_SAMPLE_PERCENT=100
ADAPTIVE_PLANNER_SCHEMA_VERSION=planner-decision-v1
```

在 Shadow 模式下，Legacy Planner 产生用户可见结果和真实 Tool 调用；Adaptive Planner 只生成并校验
`PlannerDecision`，不会执行第二次 Tool。管理员通过以下接口查看当前 Catalog/schema 下的只读对比指标：

```text
GET /api/admin/planner-shadow/metrics
GET /api/admin/agent-runs
GET /api/admin/agent-runs/{agent_run_id}/diagnostics
```

进入 5% 真实执行灰度时修改为：

```env
ADAPTIVE_PLANNER_MODE=enabled
ADAPTIVE_PLANNER_ROLLOUT_PERCENT=5
```

稳定哈希命中的 5% 用户由 Adaptive Planner 生成实际 Tool 计划；未命中用户仍走 Legacy 可见执行并保留
Adaptive Shadow 对比。因此剩余用户天然构成对照组，不能为了扩大比例关闭 Shadow 记录。扩大顺序固定为：

```text
Shadow 100%
-> enabled 5%
-> enabled 25%
-> enabled 50%
-> enabled 100%
```

任一安全问题出现时立即回退，不需要回滚数据库：

```env
ADAPTIVE_PLANNER_MODE=legacy
```

安全问题包括未知或禁用 Tool、未授权文件范围、跳过 OperationPlan 确认、重复相同 Tool 输入，或把
“可能相关”候选作为已经证实的文件事实。扩大比例前还应比较 5% 组与 Shadow/Legacy 对照组的完成率、
失败率、P95 耗时、无意义澄清率、重复调用率和同一问题二次重述率。

### 9.4 Adaptive Planner 的反馈、定位与修复闭环

分类建议已有“接受、拒绝、更正”反馈。普通对话结果还需要增加独立的通用任务反馈闭环，不能把
分类反馈误作 Planner 质量反馈。后续实现应新增 `agent_run_feedbacks`，至少记录：

```text
agent_run_id
user_id
rating: HELPFUL / NOT_HELPFUL
issue_type
comment
created_at
resolved_at
resolution_type
resolution_note
```

`issue_type` 固定为以下受控枚举，普通用户只看到中文描述，不能看到 Tool 或 Skill 名称：

```text
WRONG_FILE_SCOPE
MISSED_RELEVANT_FILE
FALSE_RELEVANCE
WRONG_TOOL_OR_ACTION
UNNECESSARY_CLARIFY
REPEATED_ACTION
UNSAFE_ACTION
ANSWER_NOT_SUPPORTED
OTHER
```

每一条负反馈必须关联原 `agent_run_id`。管理员从诊断页读取原始请求、Planner 模式、Catalog 指纹、
PlannerDecision、实际 ToolInvocation、文件范围、检索条件、异步任务状态和最终回执，再按根因处理：

| 根因 | 修复位置 |
|---|---|
| Planner 选错 Tool 或无意义澄清 | Catalog 描述、PlannerDecision 约束、Prompt、绑定规则 |
| Tool 正确但找错或漏掉文件 | 查询解析、短语策略、两阶段检索、范围澄清 |
| 文件范围错误 | 文档选择、同名选择、后端 scope 校验 |
| 有证据但回答错误 | evidence-answer Prompt、结构校验、引用校验 |
| Tool 或后台任务失败 | 对应 Tool handler、生命周期任务、存储或索引链路 |
| 当前 Catalog 缺少能力 | 生成 Capability Suggestion，人工开发、测试、注册后启用 |

用户反馈不得直接修改生产 Prompt、Tool、Skill 或 taxonomy。每个确认的问题都必须脱敏沉淀为回放案例，
包含用户请求、附件/文件范围、期望 PlannerDecision、期望 Tool 序列、期望安全边界和期望回执类别；
修复后增加 deterministic fake 回归测试，重新回到 Shadow 验证。只有“回放通过、Shadow 不再复现、
5% 灰度未出现同类反馈”同时满足，才允许扩大灰度比例。

进入下一档灰度前必须满足：安全问题为零；每条负反馈均能定位到 AgentRun 并有处置结论；修复样本已经
进入回归测试；并且检索、同名选择、文件解释、总结、分类解释、重命名、删除和恢复等关键场景均有覆盖。

### 9.5 Neo4j 与通用向量检索的上线边界

Neo4j 图谱增强分类先使用 Shadow 配置，详见第 8 节；只有真实 Neo4j smoke、投影重试、故障降级和
分类反馈评测通过后，才将 `GRAPH_CLASSIFICATION_MODE` 改为 `enabled` 并按
`GRAPH_CLASSIFICATION_ROLLOUT_PERCENT` 小范围展示分类建议。图谱结果始终先保持 `SUGGESTED` 或
`NEEDS_REVIEW`，不得自动写入正式分类。

通用向量语义检索目前不是一个可直接开启的生产开关。`EMBEDDING_ENABLED=true` 之前必须完成独立的
embedding Provider、异步回填、模型版本与维度管理、pgvector 索引、词法与向量混排、权限范围校验、
故障降级和冻结查询集评测。完成前，正式主检索仍为本地 Jieba + PostgreSQL FTS/GIN + `pg_trgm`。

### 9.6 文件检索完整性提示

聊天检索卡和 `POST /api/search` 会返回 `search_completeness`，让用户判断当前检索结果能否视作找全。
该字段由后端直接查询活动工作副本、当前检索资料和本轮检索状态生成，不能由 LLM 或前端自行推断。

| 状态 | 用户含义 | 是否可说“已找全” |
|---|---|---:|
| `COMPLETE` | 当前唯一范围内的活动文件均已具备当前索引，本轮未降级且未触及候选保护上限 | 是，仅限当前条件 |
| `PROCESSING` | 部分活动文件仍在准备解析或索引 | 否 |
| `PARTIAL` | 索引降级、已知文件失败，或匹配候选达到保护上限 | 否 |
| `UNVERIFIABLE` | 附件尚未形成活动工作副本，或用户仍需确认查找范围 | 否 |

这里的“找全”只覆盖后端已确认的文件范围和当前检索条件，不等同于“所有业务上可能相关的文件都被
理解并找到”。检索卡会同时显示范围、可检索数量和缺口数量；用户应在 `PROCESSING` 或 `PARTIAL`
状态下等待处理完成或补充条件后再次检索。

### 9.7 置信门控首次自动分类发布

从 2026-08-31 起，新部署使用以下正式默认值：上传文件先完成分类，再将工作副本发布到分类目录。
低置信度、解析失败或目标冲突仍降级到中性路径或复核状态，不覆盖原件。

```dotenv
AUTO_PRIMARY_CLASSIFICATION_ENABLED=true
AUTO_INITIAL_PLACEMENT_ENABLED=true
AUTO_CLASSIFICATION_SHADOW_MODE=false
AUTO_CLASSIFICATION_POLICY_VERSION=auto-placement-top1-test-v1
AUTO_CLASSIFICATION_CALIBRATION_VERSION=unpublished
AUTO_CLASSIFICATION_TARGET_PRECISION=0.99
AUTO_CLASSIFICATION_FULL_TAXONOMY_ENABLED=true
AUTO_CLASSIFICATION_GLOBAL_FALLBACK_POLICY=conservative-v1
AUTO_CLASSIFICATION_FALLBACK_THRESHOLD=0.90
AUTO_CLASSIFICATION_FALLBACK_MARGIN=0.20
```

Shadow 会写 `document_organization_decisions`，但不会移动已有 `ACTIVE` 文件，也不会创建
`AUTO_APPLIED` 关系。运维抽检必须排除 `feature_snapshot_json.shadow_only=true` 的结果，或将其单独
作为“如果启用会怎样”的回放数据统计。

正式默认开启后，运维应持续观察 `AUTO_ORGANIZED`、`NEEDS_REVIEW`、
`TARGET_NAME_CONFLICT`、失败率和 `ORGANIZING -> ACTIVE` 时延。如果分类定义、校准版本或
存储冲突出现系统性异常，应使用下述紧急开关停止后续新文件落位，再进行排查。

紧急停止新的自动落位只需把 `AUTO_INITIAL_PLACEMENT_ENABLED=false` 或
`AUTO_PRIMARY_CLASSIFICATION_ENABLED=false` 并重启 Worker。该操作不会移动或回写既有
`AUTO_APPLIED` 文件；既有活动文件的后续路径变化仍必须经过 OperationPlan。

## 10. WorkBuddy 本地目录与会话附件导入 MCP

图片附件桥接试点 0.1.6 在 0.1.5 的 Windows 中文输入和 Hook 时间窗修复基础上补齐外部 OCR 编排。
升级 `file-agent-workbuddy-bridge` 套件与本地 `apps/mcp` 代码后，完全退出（含托盘）并重启 WorkBuddy；
无须更新 `mcp.json` 环境变量或重启 File Agent API/worker。安装包与两种上传方式的验收要求见
[附件桥接安装说明](../integrations/workbuddy/file-agent-plugin/README.md)。只有 `image_blob_ref` 受支持；
普通本地路径文字不会触发附件导入。旧乱码提交单不能重用，应重新发送图片和新的测试编号。

图片条目进入 `WAITING_EXTERNAL_EXTRACTION` 后，必须从 `batch_get` 的
`result.external_extraction_task_id` 取得任务并调用 `extraction_claim`。WorkBuddy 随后使用已安装、已启用的
腾讯文档个人版 `ocr.extract` 对领取到的本地页逐页识别，按返回顺序拼接 `texts`，把可用的
`text_detections` 原样作为 blocks，并调用 `extraction_submit`。当前工具契约没有承诺置信度、Provider
版本或请求 ID，缺失值必须为 `null`，不得让模型估算。提交后用返回的 `filesystem_job_id` 查一次任务，
完成后再恢复批次状态；无条件重复 `batch_get`/`job_get` 不能推动 OCR。`ocr.toword`/`ocr.toexcel` 只返回
云文件链接，通用 `Read` 和图片处理套件也没有此链路所需的结构化 OCR 契约，因此都不能用于回填。
腾讯文档票据和服务可用性必须在 WorkBuddy 宿主内做真实 OCR 验收；失败时保留等待状态并报告原因，不切换
到 File Agent 后端 OCR。

## Classification v10 evaluation, pilot, and rollback

本节优先于本文件中较早的 top1 测试阈值和分类 `NEEDS_REVIEW` 描述。新策略先在正文已可靠确定学校/学院和部门时使用该部门 `.issued/.other` 范围 fallback；有可定位正式文号进入“发文”，否则进入“其他”。文件名严格文号中的机关前缀唯一映射受控部门时，也可直接进入该部门“发文”；近似编号、普通机构词或部门竞争不得应用。组织范围或部门也不可靠时使用 `system.other`。所有情况均完成归档，不建立分类待复核目录。

部署配置必须显式核验：

```dotenv
CLASSIFICATION_POLICY_BUNDLE_VERSION=workdata-v1
CLASSIFICATION_FALLBACK_CATEGORY_ID=system.other
CLASSIFICATION_QUALITY_MODE=conservative_rules
CLASSIFICATION_DIRECTORY_POLICY=CATEGORY_WITH_OPTIONAL_CONTAINER
CLASSIFICATION_PLACEMENT_ENABLED=true
CLASSIFICATION_DIRECT_REQUEST_ENABLED=true
CLASSIFICATION_RECONCILE_ENABLED=false
```

`CLASSIFICATION_QUALITY_MODE` 只允许 `shadow`、`conservative_rules` 或 `calibrated`。`calibrated` 必须有已发布的校准版本；缺失时服务应拒绝启动，不得沿用旧阈值假装已校准。新开关与旧 `AUTO_*` 自动归档开关值冲突时同样拒绝启动。`AUTO_INITIAL_PLACEMENT_ENABLED` 仅影响首次自动归档，不阻止本轮用户明确提交的分类更正或移动。

发布前在隔离受控目录运行只读评测，不连接生产数据库、不调用 placement、不复制或移动原件：

```powershell
$env:PYTHONPATH = 'apps/api'
& 'D:\anaconda\envs\myenv\python.exe' -m app.scripts.evaluate_classification_policy `
  --manifest <受控清单目录>\manifest.json `
  --taxonomy-snapshot apps\api\app\modules\classification\taxonomies\unified_school_file_classification.json `
  --rule-snapshot rules\classification-policies\workdata-v1.json `
  --quality-mode conservative_rules `
  --output-dir <新的空输出目录>
```

先冻结 19 个问题样本，再补至 200 个开发问题样本，最后用 600–1,000 个独立文件族进行校准与保留验证。Gold Label 必须独立保存、人工仲裁后才进入分母；复制件、未仲裁样本和超范围样本只作诊断。报告必须查看 Recall@8、完整 PRIMARY ID、非 OTHER 自动业务精度/覆盖率、OTHER 精度/比例、多标签精度、格式和类别分层、样本数及 Wilson 95% 区间。没有这些真实结果不得声称已完成校准或达到 98% 业务精度。

试点只覆盖隔离根的新入库文件。确认 OTHER、明确 SET_PRIMARY、明确 MOVE、歧义选择、同名冲突和进程中断恢复均有真实回执后，再扩展入口。规则回滚只切换下一批的新 bundle；不得删除人工 PRIMARY 或改变已冻结操作。暂停执行时停止接收新 placement，而已发生文件系统副作用的 operation 必须由现有恢复器完成，不能遗留文件与数据库不一致。

MCP 运行在保存源文件的用户机器上。先把允许读取的本地目录配置为逻辑根；工具调用只提交逻辑根和
POSIX 相对路径，File Agent API 不接收客户端绝对路径：

```bash
cd apps/mcp
/opt/homebrew/anaconda3/envs/py311/bin/python -m pip install -e .
export FILE_AGENT_API_BASE_URL=http://127.0.0.1:8000
export FILE_AGENT_ACCESS_TOKEN='登录后取得的访问令牌'
export FILE_AGENT_LOCAL_ROOTS='{"local-materials":"/用户明确授权的资料目录"}'
export FILE_AGENT_WORKBUDDY_ATTACHMENT_ROOTS='["/WorkBuddy/已授权附件缓存目录"]'
export LOCAL_TRANSFER_STATE_DIR="$HOME/.file-agent/transfer-state"
export LOCAL_UPLOAD_CONCURRENCY=2
export LOCAL_EXTRACTION_PAGE_DIR="$HOME/.file-agent/extraction-pages"
/opt/homebrew/anaconda3/envs/py311/bin/python -m file_agent_mcp
```

MCP 已暴露 `file_ingest`、`file_batch_ingest`、`workbuddy_attachment_ingest`、`workbuddy_submission_ingest`、`batch_resume`、`batch_get`、`job_get`、
`duplicate_review_get`、`duplicate_comparison_get`、`duplicate_decide`、`extraction_claim`、`extraction_renew`、
`extraction_submit`、`ingest_retry`、`ingest_cancel`、`file_search`、`file_read`、
`evidence_answer`、`file_search_clarification_resolve`、`file_rename`、`operation_plan_get`和
`operation_plan_confirm`。批量工具会枚举用户明确
指定的授权根内目录，固定大小、mtime 和 SHA-256，分页登记并 seal 清单，再以默认并发 2 上传；断点文件
只保存逻辑根、相对路径和快照，不保存令牌或绝对路径。恢复时以后端事实为准，只传输未接收项，不自动
重试业务失败。重复选择、OCR租约和最终回执都从后端持久化事实恢复，不能依赖聊天气泡或MCP进程内存。
`batch_get.items[]` 对已发布的 `SUCCEEDED/PARTIAL` 文件返回当前版本生效的 `primary_category` 和
`classification_outcome`，WorkBuddy 应逐文件展示主分类路径及 `CLASSIFIED/OTHER`；该回执不包含分类
证据和关键词，且不会为了展示重新执行分类。
遇到 `WAITING_DUPLICATE_CONFIRMATION` 时，WorkBuddy 套件 0.1.10 必须先调用最新 review 中每个可用候选的
`duplicate_comparison_get`，逐项展示其 `comparison_url` Markdown 链接，再询问处理决定。插件不会自动
打开浏览器窗口；若回复只有处理选项而没有链接，应先确认会话实际加载的套件版本是否仍为旧版。

WorkBuddy会话附件入口要求宿主在用户真正提交消息后传入稳定`submission_id`，并为每项传入
`attachment_id`、原始`filename`和宿主缓存`local_path`。`local_path`必须位于
`FILE_AGENT_WORKBUDDY_ATTACHMENT_ROOTS`的某个目录内；MCP拒绝软链接、根外路径和特殊文件，计算真实
快照后只向后端提交逻辑来源和multipart字节。仅选择而未提交的附件不得调用该工具；调用成功后即使
`user_request=null`也会按`AUTO_ORGANIZE + BY_CATEGORY`执行默认分类、命名、落位和索引。

WorkBuddy 5.5.3 文档附件补充：该版在真实 DOCX/PDF/XLS 消息中不生成图片 `image_blob_ref`，而在用户正文
之前的宿主上下文同时生成 `<user_references>` 和 `<attached_files>`。新版本地 MCP 只在固定会话、任务文字、
时间窗、唯一消息 ID 与双重引用一致后，允许 `.doc/.docx/.pdf/.xls/.xlsx/.txt` 进入插件私有快照缓存；
用户正文中的手写路径、伪造 XML 或单边引用均不授权。先创建
`C:\Users\zhouhexin\.workbuddy\file-agent-bridge-state\document-cache`，再将它作为第二个独立根加入本机
`mcp.json` 的 `FILE_AGENT_WORKBUDDY_ATTACHMENT_ROOTS`，原 `blobs` 根保留。不得添加整个下载目录、工作区
或 `.workbuddy` 根。修改后完全退出并重启 WorkBuddy，重新附上文件并发送归档指令；旧提交单 10 分钟后失效。
图片继续走既有 blob 路径。此兼容适配依赖 5.5.3 本机消息格式，升级 WorkBuddy 后先做格式回归；
DOC、XLSX、TXT 目前只有自动化覆盖，尚需真实 GUI 验收。

对话文件工具必须复用同一WorkBuddy线程的稳定`conversation_ref`。先调用`file_search`取得后端验证过的
`document_id`，再把ID交给`file_read`、`evidence_answer`或`file_rename`。`file_read`只接受
`READ/SUMMARY/EXPLAIN`；`file_rename.renames`每项必须同时提供`document_id/source_filename/target_filename`。
搜索使用只读API，不能把查询文字路由成文件动作；明确重命名仍由后端创建OperationPlan审计并检查当前
名称与同名冲突。首次搜索若返回需要固化的相关文件，后端会按当前用户自动创建对应的受控 WorkBuddy 会话
记录；用户无需手写或预先创建内部会话 ID。空搜索不会创建会话记录。后端若返回待确认计划，必须先用
`operation_plan_get`恢复真实状态，只在用户明确确认后
调用`operation_plan_confirm`。

`file_search` 的用户可见结果采用“文件名 / 依据 / 操作”表格。已有活动工作副本的每行会直接显示
“预览 / 下载”，点击后不要求浏览器登录；工作副本仍在后台生成时显示“工作副本生成中”。MCP 使用
`FILE_AGENT_API_BASE_URL` 把后端相对链接转换为绝对地址，因此该配置必须填写每台客户端浏览器都能访问的
局域网地址，例如 `http://10.102.4.241:8000`，不能填写服务器或客户端自己的 `127.0.0.1`。

公开文件链接没有到期时间，但仍绑定签名和活动工作副本：轮换 `JWT_SECRET_KEY`、将文件移入回收站、
删除工作副本记录或丢失当前版本物理文件后，旧链接会失效。该行为是当前“无需登录且可长期打开”要求的
明确部署选择；拿到链接且网络可达的人都能读取对应文件。部署更新后需要重建/更新 API 与 MCP 代码并
重启 `api` 和各客户端 MCP/WorkBuddy；如果 Caddy 已经转发 `/api/*`，不需要新增静态下载目录或
`python -m http.server`。

新通道相关后端配置：

```bash
INTEGRATION_INGEST_ENABLED=true
INTEGRATION_MAX_BATCH_FILES=1000
INTEGRATION_MAX_BATCH_BYTES=10737418240
INTEGRATION_USER_QUOTA_BYTES=107374182400
INTEGRATION_EXTERNAL_OCR_ENABLED=true
INTEGRATION_ALLOW_PARTIAL_EXTRACTION=true
EXTERNAL_EXTRACTION_LEASE_SECONDS=300
EXTERNAL_PAGE_RETENTION_HOURS=24
```

`INTEGRATION_INGEST_ENABLED` 默认是 `false`。只有已经配置独立试点归档根、工作副本根、授权用户和
对应 worker 后才可开启；关闭时整个 `/api/integrations/v1` 接口面返回
`INTEGRATION_INGEST_DISABLED`，不会仅靠 MCP 工具隐藏来充当安全边界。

重复候选的查看和分别下载使用浏览器页面。部署者设置
`INTEGRATION_REVIEW_WEB_BASE_URL=http://<浏览器可达的Web地址>` 后，WorkBuddy 调用
`duplicate_comparison_get` 获得不含令牌、路径或文件名的链接。2026-09-13 起，对比页及其三个固定候选
只读 GET 接口允许匿名访问：持有有效链接且网络可达的任何人均可预览、下载两侧文件，无需浏览器登录。
部署前应确认这种公开范围符合本次试点授权；普通文件接口、重复确认 `duplicate_decide` 及其他写操作
仍需登录。重复确认结束、过期或候选修订变化后旧链接不可继续读取。此功能不新增 worker；更新 API、Web
后须重启 API 并重新发布 Web；客户端 MCP 工具与 mcp.json 均无需因此改动。

外部OCR页图只在有效租约内下载；部分页面失败时成功页保留，批次最终显示`PARTIAL`及失败页范围。
服务器渲染的PDF页图超过保留期后由`FILE_OPERATION`队列清理，任务、页摘要、错误和Agent审计继续保留。
批次附带请求由`AGENT`队列执行，因此生产worker队列必须包含`AGENT`；分类/整理类文字不重复执行默认分类，
读取或总结请求在对应文件完成首次整理和索引后自动运行。
现有Windows合并启动脚本尚未内置该新队列时，另开一个CMD运行
`scripts\start-workbuddy-ingest-worker.cmd`；macOS/Linux按上文把`AGENT`加入分析worker队列。

逐文件响应包含接收、提取、整理、索引和附带请求五个独立状态；批次回执包含新增、复用、排除和实际
保留文件数。`rule_profile=content_based` 是普通目录默认值，不使用目录名推断分类；只有明确选择
`legacy_school_materials` 才启用来源目录中的职称、应聘材料包规则，来源上下文只读且不能控制目标路径。

MCP 单元测试：

```bash
cd apps/mcp
/opt/homebrew/anaconda3/envs/py311/bin/python -m pytest -q
```

迁移完成后可以在目标 PostgreSQL 执行隔离并发校验。脚本只创建
`workbuddy-pg-validation-<随机值>`临时用户及其批次，验证4路批次幂等和2路重复组唯一约束，最终按
临时用户ID精确清理；它不读取文件正文、不调用文件处理，也不能替代首批材料试点：

```bash
PYTHONPATH=apps/api /opt/homebrew/anaconda3/envs/py311/bin/python \
  -m app.scripts.validate_workbuddy_postgresql
```

首批20–30份材料完成处理后，用导入返回的批次ID生成只读验收报告。命令会对比本地冻结清单与当前
源文件的大小、mtime和SHA-256，检查服务端成员、终态、最终Document/Version/WorkingCopy映射、整理、
索引、命名回执以及刷新后重复确认是否完整；任何一项不满足都会返回非零退出码：

```bash
cd apps/mcp
/opt/homebrew/anaconda3/envs/py311/bin/python -m file_agent_mcp.pilot_validation \
  --batch-id '<file_batch_ingest 返回的 batch_id>'
```

## 11. 当前限制

- 当前已接入 OpenAI-compatible LLM 意图理解；默认 `LLM_ENABLED=false` 时仍使用 `DeterministicPlanner`。
- Adaptive Planner 已具备 Catalog 校验、步骤级绑定、3 轮规划预算、Shadow 对比和稳定灰度开关，但尚未达到生产 Shadow 观察期与默认启用门槛；当前默认只读 Shadow，不能直接改为 100% enabled。
- 现有 Tool 已统一经过输出模型校验，但部分旧 Tool 仍使用迁移期通用输出模型；进入 Adaptive 主路径的核心 Tool 需要继续收敛为各自严格业务 output schema。
- 当前已持久化 user、default workspace、message、AgentRun、ToolInvocation、Document、document_insights、document_extraction_runs、document_pages、document_classification_runs、document_category_suggestions、document_category_feedback、change_sets、change_items、operation_plans 和 operation_confirmations。
- OperationPlan 已支持工作副本重命名、移动、移入回收站和恢复；普通用户可以在 `/chat` 通过自然语言生成同名冲突、移入回收站和恢复计划，并在页面确认后执行。重命名、移动不新增工作副本版本，所有路径变更写入 `working_copy_path_records`。受管原始目录保持不变；自动永久删除仍未开放。
- 没有白名单执行器的 OperationPlan 不能确认，计划保持 `WAITING_CONFIRMATION`，不会伪造 `EXECUTED`。
- 当前已支持读取当前用户自己的原始文件元信息和解析文本内容；其他多数 Tool handler 仍是结构化占位实现。
- 当前已有最小 JWT 鉴权，但没有 refresh token、复杂 RBAC、ACL 或 admin 权限体系。
- 当前前端已有注册、登录、Chat、异步上传状态、逐文件重复确认卡和通用 OperationPlan 确认卡；同名文件处理、移入回收站及恢复均可从对话完成，独立文件管理界面仍待补充。

## 12. 维护规则

### 共享累计表格 Demo（2026-09-20）

本功能复用已有图片整理结果，不改动原有上传/OCR/分类入口。执行前先完成数据库迁移：在仓库根使用当前
Python 环境运行 `python -m alembic -c apps/api/alembic.ini upgrade head`。新增迁移为 `20260920_0001`，
只增加 `structured_datasets`、`structured_dataset_members`、`structured_dataset_exports`。

API 配置和 WorkBuddy MCP 进程环境都设置 `WORKBUDDY_STRUCTURED_DATASET_DEMO_ENABLED=true`，重启对应
API/MCP。MCP 不读取后端 `.env`，应在 MCP 的 `env` 配置中显式添加该值。安装目录中需要包含插件新增的
`skills/file-agent-structured-dataset/SKILL.md`；无需修改原附件 Hook 或已有 Skill。

Word、DOC、PDF 以及新图片宿主提取通道还需要在 API 与 MCP 同时设置
`WORKBUDDY_DOCUMENT_EXTRACTION_ENABLED=true`，并完成迁移 `20260920_0002`。只有两个 Demo 开关同时开启时，
MCP 才注册 `document_extraction_get/claim/renew/submit`。claim 会下载并校验固定原文件，正文读取必须由
WorkBuddy 的真实图片、Word 或 PDF 工具完成；File Agent 不使用服务器解析或 OCR 兜底。旧图片兼容路径不受
新文档开关影响。

使用所有登录用户共享的 ACTIVE 工作副本和数据集，不配置 owner 或新增用户授权。图片兼容路径复用已有 OCR；
Word/PDF 只接受 `workbuddy-external-document` 正文。支持 PNG/JPEG/WebP/BMP、DOC/DOCX、PDF，每文件 100 条、
每表 1000 条、最多 20 字段及固定 schema。导出按需执行，没有新增后台队列。待复核记录默认不进入合计和正式导出；
字段置信度缺失时保守待复核，不虚构 OCR 评分。

新增 API 位于 `/api/structured-datasets`，列表/创建、source、get、records、query、exports 及导出下载。
具体请求和试用流程见 [Demo 文档](2026-09-18-workbuddy-structured-dataset-demo.md)。关闭独立开关会关闭
整个 Demo 路由，不影响现有功能；数据与快照保留，下次开启后继续使用。此阶段不承诺关闭开关后仍可读 Demo。

局部验证（均在仓库根）：

```bash
python -m pytest apps/api/app/tests/test_structured_datasets.py apps/api/app/tests/test_structured_extraction.py apps/api/app/tests/test_external_extraction_api.py -q
python -m pytest apps/mcp/tests/test_dataset_tools.py apps/mcp/tests/test_client.py apps/mcp/tests/test_server.py -q
```

### 文档同步要求

以下任一内容发生变化时，必须同步更新本文和 `README.md`：

- 启动命令。
- 服务端口或 host。
- Python 环境或依赖安装方式。
- 前端依赖安装方式或启动命令。
- 测试命令。
- 新增或删除可直接调用的接口。
- 当前限制被解除，例如接入数据库、真实文件解析、大模型 Planner 或鉴权。

## WorkBuddy Excel 统一任务升级（0.1.32）

1. 同步最新 API、worker、MCP 代码。先备份数据库，再在 API 环境运行 alembic upgrade head；
   当前新增 head 为 20260922_0002。未在本次开发操作中自动执行生产迁移。
2. 重启 API、消费 STRUCTURED_EXTRACTION/归档相关队列的 worker，以及 WorkBuddy 使用的 MCP 进程。
3. 安装 integrations/workbuddy/file-agent-marketplace-0.1.32.zip，新建会话；
   检查新增 structured_dataset_preview/confirm/commit/task_get 是否可见。
4. 先用合成模板与材料验收：预览无写入、确认或明确直接保存后发布、数据格末尾勾、
   表头/其他工作表不变、列表/实际 basename/下载名一致、版本递增、重复 commit 不增行。
5. WAITING_DEPENDENCY/PREPARING_TARGET 不能报完成；按固定来源或转换 job 检查，完成后继续同任务 commit。
   发布失败不重复 append；目标占用先恢复原任务，不能用直接数据库改状态或本地编辑绕过。
6. 升级服务可用 python -m http.server 8175 --bind 127.0.0.1 --directory integrations/workbuddy。
   8175 仅提供 ZIP，不是 API 端口；包内 Skill 更新不能替代服务器代码与迁移。

## WorkBuddy 复杂模板安全修复（0.1.33）

本次没有新增数据库迁移。先同步 API、STRUCTURED_EXTRACTION worker 和 MCP 代码并重启对应进程，
再安装 `integrations/workbuddy/file-agent-marketplace-0.1.33.zip`，完全退出并重开 WorkBuddy。
旧 `.xls` 复杂模板若 WorkBuddy 只返回普通 SHEET 文字、没有真实 TABLE_CELL 坐标，
现在应在转换排队前返回 `TARGET_EXCEL_HEADER_CELLS_MISSING`；不要反复提交同一预览，
需换用能读取真实网格的宿主能力或上传可读取的 `.xlsx`。转换任务的校验失败会使父表格任务
进入 `NEEDS_INPUT`，其他最终失败为 `FAILED`；`task_get` 返回 job ID、错误码和 `create_new_preview`。
旧版已失败但父状态仍是 `PREPARING_TARGET` 的任务，读取状态时也会显示失败终态。
这些变更不自动迁移或修改既有用户 Excel；成功任务仍按原目标版本与工作副本发布。

## 盖章项目模板身份列（0.1.34）

同步最新 API/MCP 代码并重启进程，安装 `integrations/workbuddy/file-agent-marketplace-0.1.34.zip` 后
重开 WorkBuddy。无新增数据库迁移。仅在盖章项目专用 Skill 中，把目标 Excel 物理 B–I 列作为
身份字段直接按真实原文填写；这些列不要求盖章审批或资格 `assessment`，也不加勾。
仍需检查逐格原文证据和本轮预览/直接保存授权。A 列及 B–I 以外的业务列保持原规则；
普通结构化表格任务不得设置 `identity_column_range`。建议用一份含 A:J 的合成模板验收：
B–I 直接填值且无勾，J 的盖章资格列仍须审批并仅在整列满足时末尾加一个 `√`。

## WorkBuddy 完整提取任务长等待修复（0.1.35，待部署）

同步 API、MCP 代码并重启 API 与 WorkBuddy MCP/宿主，安装
`integrations/workbuddy/file-agent-marketplace-0.1.35.zip`；本次没有新增数据库迁移。
完整文档提交的任务状态是 `COMPLETE`，再次领取应返回 `EXTRACTION_ALREADY_COMPLETED`，
不再重复识别。若历史任务已有完整 WorkBuddy 提取运行、却因旧版状态错配显示 `CLAIMED` 或
`WAITING_EXTERNAL_EXTRACTION`，从原任务 ID 调用 MCP `document_extraction_resume`；服务端只在
源版本/哈希、提交指纹、完整运行和页面均匹配时继续原归档任务，返回原 `filesystem_job_id`，
重复调用不得创建新 job。没有完整结果时恢复返回 `EXTRACTION_RECOVERY_NOT_AVAILABLE`，应按原
提取路径处理，不能伪造提交。

盖章项目专用任务必须先验收上传 Excel 的真实工作表和表头网格，再领取 PDF 任务。
旧 `.xls` 复杂模板若当前 WorkBuddy Provider 只能给纯文本、没有真实 `TABLE_CELL` 坐标，
应立即报告并请用户换用可返回结构化网格的能力或上传 `.xlsx`；不得先等待 PDF OCR。
已有 OCR 结果的复用策略没有变化。部署后以真实 WorkBuddy 会话验收，不把局部测试当作已完成验收。

## 盖章项目专用 Skill 默认直写（0.1.36，待部署）

安装 `integrations/workbuddy/file-agent-marketplace-0.1.36.zip`，同步最新 MCP 工具说明并重启
WorkBuddy/MCP；本轮只调整专用规则与工具路由说明，不新增数据库迁移，也不修改 OCR 结果复用。
该专用流程默认使用 `WORKBUDDY_DOCUMENT + DIRECT_ARCHIVE` 与 `DIRECT_SAVE`：真实读取、目标
网格和证据校验后，技术性 `structured_dataset_preview` 固定候选指纹，随即 `commit` 发布 Excel，
不等待人为确认。用户本轮明确要求先复核时仍按 `CONFIRM_BEFORE_SAVE/REVIEW_REQUIRED` 执行。
普通显式提取继续默认复核。缺少真实单元格坐标、印章证据、可写记录或目标版本冲突时必须停止，
不能因为跳过人为确认而跳过安全校验或生成只有标题行的文件。

## WorkBuddy 文档提交租约过期后的恢复（2026-09-23）

若 WorkBuddy 长时间读取后提交失败，先通过任务查询区分 `CLAIMED` 且
`extraction_run_id=null` 的未保存任务和已经保存完整运行的任务。前者若确认记录是
`CONFIRMED`、`saved_at=null`，应在更新 API 代码并重启 API 后，用原 WorkBuddy 会话的
固定本地草稿重新领取有效租约，按原 `result_digest` 提交相同正文；MCP 缓存提交工具
可在租约过期时续接，但不得重新编造证据或直接追加 Excel。缓存草稿遗失时须重新读取
来源、预览/确认或按专用直写规则重新建立固定提交，不可从数据库摘要反推正文。

此次后端修复使续租失败立即回滚、完整结果提交的同步数据库步骤不再占用异步事件循环。
无需数据库迁移，也不需因该修复重启 worker 或重新打包插件；必须重启运行旧代码的 API。
诊断锁等待时可只读查看 `pg_stat_activity` 的 `state`、`wait_event_type` 与
`pg_blocking_pids(pid)`。仅在确认具体过期会话、业务提交尚未成功后，才由运维定向终止
对应 PostgreSQL backend；不要批量杀连接或直接改任务状态。API `/openapi.json`
可用于检测事件循环响应；`/api/health` 还检查图谱服务，可能因外部依赖耗时，
不能单独用它判断文档提交接口是否仍被锁住。

## WorkBuddy 目标 Excel 已提取但仍等待归档（2026-09-23）

若目标 Excel 的文档任务为 `COMPLETE`、近似查重记录为 `RESOLVED/CONTINUE_UPLOAD`，
而上传条目和归档记录仍为 `WAITING_EXTERNAL_EXTRACTION`、归档 job 为空，属于旧版
`COMPLETE` 与 `COMPLETED` 判断错配。更新 API 代码并重启 API 后，先通过原任务 ID
调用受控 `document_extraction_resume`；它只在固定源版本、哈希、提交指纹、完整运行和
已确认近似查重决定均吻合时补建原 ARCHIVE job。不能用 SQL 直接把状态改为成功，也不要
重新 OCR 或重新提交重复决定。ARCHIVE/IMPORT worker 完成工作副本后，再对原表格任务
调用 `structured_dataset_commit`；该调用会先同步异步归档的上传条目投影，再验证活动
工作副本与 WorkBuddy 运行。只有返回 `COMPLETED` 且文件列表、实际文件名与下载
均验证通过，才能报告 Excel 已生成。此修复无需数据库迁移或插件重新打包。
若旧 `.xls` 转换后出现 `TARGET_EXCEL_SCHEMA_CONFLICT`，先逐项核对 Sheet、完整布局、
物理列和表头；服务器仅兼容合并表头的 ` / ` 层级分隔符与重复叶标题的真实列号后缀。
任何字段文字、列顺序或文件名变化仍应停止，不能手工修改已确认草稿绕过指纹。
若 `structured_dataset_commit` 返回 `APPROVAL_DECLARATION_REQUIRED`，先看错误详情中的
`column`、`record_index` 和字段标题；`task_get` 也保留这些定位元数据。尚无数据修订时，
原任务进入 `NEEDS_INPUT`，不可通过重复提交同一摘要修复。重新核对 PDF/OCR：L 列年度优秀的
`declaration` 与 `seal` 应引用同一段真实方章内原文；普通审批列不得用错字或截断的
“属实”声明凑数。重建候选、预览和摘要；不能直接改旧任务或放宽审批校验。新任务首次提交
会在旧 `.xls` 格式转换前先拒绝这些明显无效的审批引文，以免再次产生只有表头的目标副本。
## 累计 Excel 发布加固部署与恢复（2026-09-24）

2026-09-28 修订：Excel 新建、续写和已发布行定向更正默认直写，仅用户明确要求先复核时才等待确认；
重复文件确认及目标歧义选择不变。本节下文有关“更正必须人工确认”的旧表述以此修订为准。
详见 [Excel 直写与目标选择修订](2026-09-28-workbuddy-excel-direct-save-and-target-selection.md)。

本次代码引入 `structured_dataset_publications` 和 `structured_dataset_corrections`，不能只替换 API 或插件文件。先备份数据库和 `WORKING_COPY_STORAGE_ROOT`，保持 `WORKBUDDY_EXCEL_WRITEBACK_ENABLED=false`，在部署窗口执行 `python -m alembic -c apps/api/alembic.ini upgrade head`，确认当前 head 为 `20260924_0002`，再重启 API 与消费 `STRUCTURED_EXTRACTION` 的 worker。API 启动时和该 worker 每约 30 秒会重试 `DB_COMMITTED` 发布记录。旧 `structured_dataset_export` 也使用相同发布记录，因此这一步对旧功能同样必要。MCP 端 Excel writer、新增的 `excel_writeback_correction_checkout/apply/confirm/publish` 和 Skill 均需部署；真实 WorkBuddy 测试前更新插件并新开会话，不要仅更新 Skill 文本。修正当前已发布行时先用数据集 query 取得稳定 `record_id`，再核对实际数据行号；更正必须逐格预览并确认，不能再次 append。

若任务或旧 `.xls` 格式提升 Job 显示 `PUBLISHING`，或当前工作副本下载返回 HTTP 423，先只读核对 `structured_dataset_publications` 的状态、候选版本 ID/SHA、`working_copies.current_version_id` 和同名可见文件哈希；不要删除目标文件、直接改任务状态或重新追加同一来源。API/worker 恢复器只从不可变版本补发并幂等完成，不重新创建成员或版本。连续 5 次文件同步失败会置 `NEEDS_REPAIR`，需人工查明存储权限、磁盘和版本一致性后再处理；不要盲目清表或重置 `active_task_id`。旧历史导出可以按版本下载，但当前版本在同步完成前不能作为已发布结果交付。

已绑定任务和基线版本的 `DATASET_VISIBLE_SYNC_FAILED` / `NEEDS_REPAIR` 可用受控命令补发。先确认文件占用/权限故障已解除，并从独立只读对账得到当前可见文件 SHA-256；该值必须与发布记录的基线或候选版本一致。命令默认只读，确认输出中的候选哈希与发布记录一致后再加 `--apply`：

```powershell
cd apps/api
python -m app.scripts.repair_structured_dataset_publication --publication-id <publication-id> --expected-visible-sha256 <visible-sha256>
python -m app.scripts.repair_structured_dataset_publication --publication-id <publication-id> --expected-visible-sha256 <visible-sha256> --apply
```

命令在数据库行锁下复核当前版本、任务、不可变候选、基线和可见文件，再调用原发布协调器；可见文件有未知修改、候选损坏或数据库关联不一致时拒绝覆盖。完成后核对发布记录/任务 `COMPLETED`、同名文件 SHA 等于候选 SHA、`active_task_id` 已清空，以及成员数量未增加。其他 `NEEDS_REPAIR` 错误码仍需单独对账处理。

## WorkBuddy 手工补全 Excel 回传（2026-09-29）

先部署当前 API 与 MCP 代码并重启相应进程，再安装 `integrations/workbuddy/file-agent-marketplace-0.1.53.zip`、新开 WorkBuddy 会话。用户编辑前对完整文件名调用 `excel_manual_revision_checkout`，保存返回的版本 ID、SHA 和 revision；上传补好的同名 XLSX 时，以本轮可信 `submission_ref` 和这三个冻结值调用 `excel_manual_revision_publish`。仅在 `COMPLETED` 且下载字节与上传文件一致时交付。不能把补全文件再走首次目标注册或普通附件归档；若服务器版本变化，重新 checkout 最新文件并重新合并用户补充值。完整约束见 `docs/2026-09-29-workbuddy-manual-excel-revision.md`。

新回传接口整个 multipart 请求限制 36 MiB，单 XLSX 限制 32 MiB；还会拒绝超过 64 MiB 解压量、单 XML 部件超过 16 MiB、异常 ZIP/OOXML 结构。反向代理应配置与 36 MiB 上限协调的请求体限制。真实验收至少分别覆盖直接保存、人工复核、旧导出、同名连续追加、文件列表状态、下载字节和文档版本；未完成 PostgreSQL 迁移与真实 WorkBuddy 验收前不要开启新入口灰度。

## WorkBuddy 已保存正文定向读取提速（2026-09-24）

部署更新后的 API、MCP 与插件 Skill 后，新会话可先调用 `structured_dataset_source(mode="INDEX")`
获取固定版本、提取运行及区段序号，不回传正文；再用相同 ID 和重复查询参数 `unit_orders=0&unit_orders=3`
只读所需区段。MCP 的 `unit_orders` 参数是整数列表。旧调用不带 `mode/unit_orders` 时仍返回完整正文。
来源证据、印章、身份、审批和 Excel 版本校验都不变；索引页号不可当作已读取的证据。若模板页码
不匹配，须补读相关区段或整份已缓存正文，不能省略必要的判断。等待异步依赖时查询原任务状态，
不要在状态未变化时反复调用 `structured_dataset_commit`。此改动不需要新增数据库迁移，
但必须重启 API 和 WorkBuddy MCP 并安装新版插件后新开会话；真实端到端耗时仍需重新测量。

## WorkBuddy 教授业绩 A–AA 整行填表（2026-09-30）

> 历史流程：2026-10-09 已从插件移除 `file-agent-full-professor-excel` Skill。以下 0.1.55 操作说明仅供旧版本排障；当前插件不提供 A–AA 完整填报，明确请求该能力时停止并说明不支持。

部署当前 API 与 MCP 代码，保持 `WORKBUDDY_STRUCTURED_DATASET_DEMO_ENABLED=true`、
`WORKBUDDY_DOCUMENT_EXTRACTION_ENABLED=true`、`WORKBUDDY_EXCEL_WRITEBACK_ENABLED=true`，
重启 API、文件队列 worker 与 MCP，再安装 `integrations/workbuddy/file-agent-marketplace-0.1.55.zip` 并新开 WorkBuddy 会话。
首次消息附一份 XLS/XLSX 和 1–20 份 PDF；后续只附 PDF，并在任务文字中写出完整已发布 `.xlsx` 文件名。
新入口 `full_professor_excel_sources_ingest` 固定附件顺序与目标，随后按
`file-agent-full-professor-excel` 完成 PDF 一次读取、逐列印章验证、整行写回和一次发布。
只有返回 `COMPLETED`、`excel_published=true` 及当前版本下载资源才算成功；待核对 OCR 格可见但不参与核验或合计。
本版不新增数据库迁移，OCR 仍使用完整页面契约，不能宣称已按区域减少 OCR 页数。

## WorkBuddy 定向教授汇总表 L 列倒序找页（2026-10-08）

当前 Skill 已切换到[固定第 25 页 v4 方案](2026-10-08-workbuddy-l-fixed-page25-plan.md)：新签发任务只冻结第 1、3、25 页；不足 25 页或第 25 页裁剪图无真实考核栏目时 L 留空，不向前查找。未完成的 v2/v3 可调用 `scoped_pdf_fixed25_upgrade`（API 为 `POST /api/integrations/v1/scoped-pdf-sources/{task_id}/fixed25-upgrade`）受控重签。须同时部署 API/MCP、重启服务并重新安装插件 0.1.62；无数据库迁移。下文 v3 倒序说明仅供旧任务排障。

0.1.61 补充：v4 的 B–I 可逐列留空，PDF `fields` 仅包含有证据的列；写回候选对缺失列使用 `SOURCE_FIELD_NOT_FOUND` 或 `OCR_UNREADABLE`，`rows` 省略这些物理列键。服务端仍校验所有已填写值的正式来源证据，L 继续只看第 25 页。需同步更新 API/MCP 和插件，无数据库迁移。

新签发的定向 PDF 任务使用 `workbuddy-scoped-pdf-v3`。部署同一版本的 API、MCP 和插件 `0.1.59`，重启 API、文件队列 worker 与 MCP，再完全退出并重开 WorkBuddy、新建会话；只更新 Skill 文本不能使用新工具。保持现有集成、文档提取、结构化数据集和 Excel 写回开关配置。本次发现进度写入已有任务 JSON，不新增数据库迁移；旧 v1/v2 任务本身不改写，未完成的 v2 可按下文受控重签。

新 MCP 工具 `scoped_pdf_review_probe` 每次只下载服务端当前候选页；`scoped_pdf_review_probe_submit` 回传该页真实 OCR 文本、图像 SHA 与栏目标题框；`scoped_pdf_review_region` 仅在找到栏目后下载冻结的真实栏目图。对应 API 为 `GET /api/integrations/v1/scoped-pdf-sources/{task_id}/review-probe`、`GET .../review-probe/image`、`POST .../review-probe/results`。工作流按末页至首页逐页递减，命中即停；查完仍未找到时 L 留空，原因是 `ANNUAL_REVIEW_NOT_FOUND`。正式写回仍要求 B–I 和 L 同轮提交，且使用定位后当前 `scope_digest`。详见 [倒序找页方案](2026-10-08-workbuddy-l-reverse-page-discovery-plan.md)。

2026-10-08 补充：0.1.59 增加已签发但未完成的 v2 固定末页任务升级。先用 `scoped_pdf_source_get` 看 `provider_contract_version`；若为 v2，调用 `scoped_pdf_review_discovery_upgrade(task_id)`，用返回的新 `task_id` 重新 claim，再走倒序找页。对应 API 为 `POST /api/integrations/v1/scoped-pdf-sources/{task_id}/review-discovery-upgrade`。旧租约、旧 L 图像和旧 `scope_digest` 立即作废；不要向旧任务重试提交。升级过程复用原归档 PDF，不重新上传，也不需要数据库迁移。安装插件 0.1.59 前仍须同步部署 API/MCP 并重启；仅替换本地 Skill 不会让服务端接受升级调用。

如果新版任务已显示 `FOUND`，但下载的 `annual_review` PNG 没有真实考核正文，调用 `scoped_pdf_review_region_reject` 提交该图 SHA、当前 Worker/token 与 `HEADING_ABSENT` 或 `SECTION_OUTSIDE_CROP`。服务端退回到前一页继续查找，不能把签字/审批文字提交为 L。对应 API 为 `POST /api/integrations/v1/scoped-pdf-sources/{task_id}/review-region/reject`；退回后须使用新的 `scope_digest`。真实栏目只有非优秀年度或字迹不清时按原栏目留空，不用退回接口跳页。

## 固定证据输入的输出额度对照（2026-11-09）

Harness安全反馈整理已实现，具体命令和验收见[第一步交付记录](evidence-evaluation-test/harness-step1-acceptance.md)。项目根执行`python scripts/run_evidence_test.py harness prepare --dataset ... --baseline ... --history ... --output ...`，路径相对于独立测试目录，仅整理既有报告，不连接数据库或模型。输出必须在`runtime/evidence-test/experiments/harness-v1/`子目录，拒绝覆盖。

第二步[LLM建议与校验](evidence-evaluation-test/harness-step2-acceptance.md)已实现：`python scripts/run_evidence_test.py harness propose --feedback experiments/harness-v1/step1-real-v1 --output experiments/harness-v1/step2-live-v1`默认仅检查，显式追加`--live`才请求一次真实建议模型。建议请求固定输出上限3000、HTTP超时60秒、重试0次；返回VALIDATED、NO_CHANGE、REJECTED或OPTIMIZER_FAILED。VALIDATED仅表示候选通过规则，不代表效果已验证；当前没有run能力，不执行建议、不改env或Shadow。真实模型调用未在本轮开发中执行。

第三步[受控复测与独立比较](evidence-evaluation-test/harness-step3-acceptance.md)已交付，上段“没有run能力”为第二步历史状态。现在`harness run --feedback ... --proposal ... --output ...`默认只检查，显式`--live`执行控制与候选各三题三轮；建议已消费1次，总上限19次/活跃1800秒。只接受真实VALIDATED建议，120秒仅对离线Profile生效，不改普通env上限。同一建议有一次性租约，不能换目录续领；中断不自动恢复。`harness compare --experiment ...`只读重算Gold及全部轮次，未完成为INCONCLUSIVE，篡改为INVALID_EXPERIMENT。源码、数据或其他配置不同先停止，旧文件不覆盖，不自动应用或上线。

第四步[完整离线流程与历史反馈](evidence-evaluation-test/harness-step4-acceptance.md)已交付，相关307项测试通过。根目录运行`python scripts/run_evidence_test.py harness cycle --dataset datasets/frozen-real-v1/cases-v1.json --baseline datasets/frozen-real-v1/runs/live-output6000-v1-01.json --history datasets/frozen-real-v1/runs/live-v1-01.json --experiments experiments/harness-v1/step3-live-v1 --output experiments/harness-v1/cycle-live-v1`默认检查，追加`--live`才启动一个候选的完整流程，最多19请求/1800秒。NO_CHANGE、拒绝或建议失败立即结束；本轮实验独立重算后生成v2反馈，旧产物保持不变。同条件重复的完整NO_GAIN/REGRESSION候选会被拒绝。`harness inspect-cycle --cycle experiments/harness-v1/cycle-live-v1`只读检查；下一轮用新输出目录并加`--previous-cycle experiments/harness-v1/cycle-live-v1`继承历史，再明确`--live`才调用，不恢复旧请求。最多9条既有历史、嵌套8层、输入64000字符，超过拒绝。复用现有Python及测试env，不需数据库或检索服务；本次开发未追加真实模型调用。

首轮路由实验见[最小开发方案及验收](evidence-evaluation-test/routing-harness-minimal-plan.md)。`harness routing-prepare --user-id ... --run-ids ... --case-ids ... --output datasets/routing-real-v1`只读导出本人已结束任务及当前Catalog。人工填写gold-draft后，`routing-freeze --inputs ... --gold ... --output ...`绑定输入与Gold。`routing-cycle --dataset ... --output experiments/harness-v1/routing-live-v1`默认只检查，`--live`执行一次建议及同版首轮规划对照；`--previous`继承先前实验历史，`routing-compare --experiment ...`只读重算。路由实验默认每组一轮、总19请求/1800秒，可显式授权至1000请求/7200秒；每题规划上限3请求，所有回退、Shadow请求和建议计入。真实运行须同时有正文问答和正常文件列表标签。当前仅评分INITIAL_ROUTING及声明文件范围，原问题的实际检索与最终答案尚不参与该评分。普通日志在离线规划上下文仅输出事件/状态/错误码/耗时，完整任务产物在私有实验目录。

建议阶段输出截断时，可为新实验显式传`--advisor-max-output-tokens 8000`，支持3000/6000/8000，默认3000。该授权只作用于ADVISOR，PLANNER仍为3000；检查输出的request_limits及实际calls记录会展示各自额度。旧授权未含该字段时按3000读取。使用新输出目录，现有路由两题可直接复用，示例见[独立额度复测命令](evidence-evaluation-test/routing-harness-minimal-plan.md#11-独立建议器额度与本次复测)。

具体步骤见[输出额度单变量对照](evidence-evaluation-test/output-budget-comparison-steps.md)。先在项目根执行 `/opt/homebrew/anaconda3/envs/py311/bin/python scripts/run_evidence_output_budget.py`，仅检查原三题数据及配置一致性；检查通过后显式追加 `--run` 才执行三题三轮live，会调用已配置模型。独立配置为 `runtime/evidence-test/experiments/output-budget-6000.json`，仅将输出上限从3000改为6000，超时仍60秒；不修改原env，不重启API/worker，不重复检索。旧报告保留，新结果另存 `runtime/evidence-test/datasets/frozen-real-v1/runs/live-output6000-v1-01.json`，禁止覆盖。输入、人工标签、其他评估配置或代码与基线不同则停止。不要通过在旧启动器前设置环境变量来覆盖额度，该启动器会清除终端应用变量。

Harness自主补丁四阶段已实现，见[大白话测试步骤](evidence-evaluation-test/harness-self-improvement-usage.md)。项目根运行`python scripts/run_evidence_test.py harness self-feedback --experiment experiments/harness-v1/routing-live-v3 --output experiments/harness-v1/新的反馈目录`只读整理根因；本机已有`root-cause-routing-v3-v1`可直接使用。`self-cycle --feedback experiments/harness-v1/root-cause-routing-v3-v1 --dataset datasets/routing-real-v1/cases-v1.json --output experiments/harness-v1/self-live-v1 --max-rounds 2 --max-requests 26 --advisor-max-output-tokens 8000 --planner-max-output-tokens 3000`默认检查，追加`--live`才生成候选并复测；多轮共用请求和时间预算。`self-compare --experiment ...`独立重算，`self-propose`可只生成补丁，`self-sandbox-check --output ...`只验证本机隔离。首版仅支持macOS和legacy首轮规划，只能修改指定搜索前置判断，隔离不可用则停止；不连接业务库、不执行文件Tool、不自动写回活动源码。无需安装依赖或重启API/worker。工程验收零真实模型调用，真实效果待显式live。

Adaptive独立评测A阶段另增`planning-evaluate`、`planning-compare`，完整命令见[基线测试步骤](evidence-evaluation-test/harness-adaptive-stage-a-usage.md)。在项目根执行`python scripts/run_evidence_test.py harness planning-evaluate --dataset datasets/routing-real-v1/cases-v1.json --planner-mode enabled --output experiments/harness-v1/adaptive-baseline-v1 --max-requests 6`只检查；追加`--live`才调用真实模型，在隔离原版副本中测两题首轮规划，不调用建议器或业务Tool。模式只作用于新实验，不修改env、源数据或线上模式。`planning-compare --experiment experiments/harness-v1/adaptive-baseline-v1`不调用模型、不写入产物，并重放实际模式与回退；回退不能计作Adaptive独立成功。已有`self-cycle`仍限legacy代码候选，Adaptive策略修改使用下述B阶段独立入口。

Adaptive策略B阶段已实现，完整命令见[模型自主改进规划提示](evidence-evaluation-test/harness-adaptive-stage-b-usage.md)。项目根执行`python scripts/run_evidence_test.py harness adaptive-cycle --baseline experiments/harness-v1/adaptive-baseline-v1 --output experiments/harness-v1/adaptive-policy-v1 --max-requests 13 --advisor-max-output-tokens 8000 --planner-max-output-tokens 3000`默认只检查；追加`--live`才请求一个模型生成的通用提示补充说明，并在隔离副本中对照原版、候选两组规划。原提示逐字保留，只追加说明，不修改活动源码、env或数据库；建议器和规划独立输出额度、共享13次/1800秒授权，不自动续跑或重试。`adaptive-compare --experiment experiments/harness-v1/adaptive-policy-v1`只读核验实际补丁和两组模型结构，不再调用模型。允许有依据的NO_CHANGE；回退不能冒充Adaptive成功。A-v1仅在已知执行器身份、原快照与当前源码完全一致且原决策可重放时兼容，原实验不改写；更换模型/接口需新A基线。C的扩大验证和D的实际检索、回答仍未接入。

B反馈补全：首轮`adaptive-policy-v1`真实结果为NO_GAIN，两组各1/2。新实验改用全新输出`experiments/harness-v1/adaptive-policy-v2`，其余输入和13次/1800秒预算不变，完整检查/live/比较命令见[新版反馈复测](evidence-evaluation-test/harness-adaptive-stage-b-usage.md#8-补齐机器反馈后生成一个新候选)。默认检查显示`feedback.schema_version=adaptive-policy-feedback-v2`、原始目标/动作诊断条数与契约问题计数；两题均有自由intent，但仅一题路由错误，不能把契约计数当作错题数。建议器现在明确区分原始目标、发现步骤和应用映射，不依据尚未执行的检索断言失败；具体候选仍由模型生成，允许NO_CHANGE。旧v1使用登记版本按原反馈与原Prompt只读重算，不改写旧NO_GAIN；无需改env或重启服务。

C扩大重复验证已开发，见[C操作步骤](evidence-evaluation-test/harness-adaptive-stage-c-usage.md)。固定B-v2已验证候选，不重新运行adaptive-cycle。先用`adaptive-validation-prepare --candidate ... --inputs ... --output datasets/...`合并真实任务，在独立`annotations-draft.json`确认路由、可选决策类型、文件族和开发/保留分组；`adaptive-validation-freeze --draft ... --annotations ... --output ...`另存冻结集，拒绝未确认或跨组泄漏。`adaptive-validate --dataset ... --output ... --repetitions 3 --max-requests <明确额度>`默认零调用检查，追加live才执行两组重复；`adaptive-validation-compare --experiment ...`只读重放。上界为2×题数×轮数×3，无建议器调用，总时限默认3600秒、最多7200秒，时限不足保留未运行分母，不自动续跑。14题已人工确认并冻结（开发10/保留4），首次C因旧模型额度耗尽INCONCLUSIVE。当前模型已经更换，按[第11节](evidence-evaluation-test/harness-adaptive-stage-c-usage.md#11-旧模型额度耗尽使用新模型重新对照)使用新输出`adaptive-validation-v2`并显式增加`--allow-model-profile-change`。默认仍拒绝模型或接口改变；显式允许后两组共用当前固定配置，记录来源/实际配置与逐调用身份，比较器独立核对，不能把新旧模型分数相减当优化收益。旧C按已知旧执行器只读核验，不补写新字段。R035预检仍不属于有效Adaptive比较，不因此改评分；明确附件/澄清覆盖仍未采集。不改env、服务或活动提示。

C的Codex登录模式：`adaptive-validate`显式增加`--provider codex-login --codex-model gpt-6.1-sol --allow-model-profile-change`，新输出为`experiments/harness-v1/adaptive-validation-codex-v1`；完整命令见[C操作第12节](evidence-evaluation-test/harness-adaptive-stage-c-usage.md#12-改用本机已经登录的codex)。只复用已安装CLI的ChatGPT登录，不读取/复制auth token，不改现有API参数或正常服务。默认执行本机版本及登录检查、零模型调用；显式live才请求模型。CLI在临时空目录忽略用户配置，禁用工具，macOS另限制项目读写与其他程序执行，候选仍使用原隔离。Profile记录Provider、CLI/包装身份、`CODEX_INVOCATIONS`计数和`output_token_limit_enforced=false`：不能把CLI内部HTTP次数或3000请求值当作精确HTTP预算/Token硬上限。实际返回用量记账，缺失记未知；Codex账号仍有额度，失败不自动转回原API。新v3独立比较继续兼容已知旧C-v1/v2，旧目录不改写。

C模型选择支持env：在`runtime/evidence-test/.env`配置`EVIDENCE_HARNESS_PROVIDER=codex-login`、`EVIDENCE_HARNESS_CODEX_MODEL=gpt-6.1-sol`和`EVIDENCE_HARNESS_ALLOW_MODEL_PROFILE_CHANGE=true`，命令不需重复三个选择参数。完整步骤见[C操作第13节](evidence-evaluation-test/harness-adaptive-stage-c-usage.md#13-在env中切换codex和原api)，方案见[env配置方案](evidence-evaluation-test/harness-provider-env-plan.md)。切回原API只改Provider为`openai-compatible`，原`LLM_API_KEY/LLM_BASE_URL/LLM_CHAT_MODEL`继续有效，env中保存的Codex模型在API模式忽略。CLI优先于env；`--no-allow-model-profile-change`可明确关闭许可。未配置新键时仍是原API及严格同模型检查；非法枚举/布尔拒绝，不静默转接口。配置只在CLI启动时于宿主解析，候选快照与实际规划Settings不变，v3协议及历史重放不变。检查显示`configuration_sources`，不请求模型或创建实验目录；本机env已按用户要求设为Codex。

Codex启动事件修复：`item.type=error`是官方协议中的非致命提示，不能与Shell/MCP/文件变更等操作事件混为一谈；原适配器曾因此把整批156次调用误拦截。现在单独记录`codex_event_diagnostic`的有限类型/原因线索，仍要求单轮、明确完成、合法JSON及无工具事件，error通知继续等待真实终态，turn.failed等仍失败，不记录错误原文或认证。先运行`python scripts/run_evidence_test.py harness codex-probe`零调用检查，显式`codex-probe --live`才以固定假问题调用一次，不用真实题目/Gold、不创建实验、不自动重试。成功前不再跑整批；成功后换新输出`adaptive-validation-codex-v2`。见[C操作第14节](evidence-evaluation-test/harness-adaptive-stage-c-usage.md#14-codex启动事件修复后先单次探针)及[修复方案](evidence-evaluation-test/harness-codex-startup-event-fix.md)。已知旧C-v3执行器仍只读重放，失败v1保留，模型env不自动替换。

Codex HTTPS模式：本机HTTP可达、WebSocket被对端重置时，在测试env设`EVIDENCE_HARNESS_CODEX_TRANSPORT=https`；命令可通过`--codex-transport auto/https`覆盖。独立Provider ID保持ChatGPT认证、原生端点选择和模型，明确禁用WebSocket，不改全局Codex配置或原API。HTTPS Profile含`transport=HTTPS_SSE`和独立adapter_ref，配置请求/流重试0，但内部HTTP次数仍不等于CLI预算。顶层error通知后CLI仍可能继续运行，适配器现在等真实终态；失败终态、退出码、JSON、工具与60秒时限仍校验。先用codex-probe --live单次验证，不能将HTTP可达检查当成推理已成功。见[C操作第15节](evidence-evaluation-test/harness-adaptive-stage-c-usage.md#15-websocket被重置时改用https)及[方案](evidence-evaluation-test/harness-codex-https-fix.md)。

开发集自主迭代：新增`adaptive-iterate --source ... --output ... --max-requests ...`，默认只读核验C来源、提取开发诊断、检查当前Provider，零模型调用且不创建输出。显式`--live`才进行最多1—3轮“LLM建议→真实提示差异→OS隔离原版/候选→独立重放→自动反馈下一轮”。全局Journal覆盖建议、失败和回退，不按轮重置；各轮均与同一原版比较，不复制保留题或向模型发送Gold。`adaptive-iteration-compare --experiment ...`只读重算全部连接与成绩。当前只优化规划追加说明，固定预检仍报告不可覆盖，严格验收不放宽，保留集和实际检索/回答另行验收，不自动改正式服务。完整参数、预算、停止原因和私有文件见[自主迭代操作文档](evidence-evaluation-test/harness-adaptive-iteration-usage.md)，设计见[最小方案](evidence-evaluation-test/harness-adaptive-iteration-plan.md)。原API/Codex env沿用，无需服务重启。

迭代v2引用协议：建议器只选择带轮次的短反馈编号，原反馈哈希和源码哈希由宿主冻结绑定；输出schema枚举本轮允许编号，未知、截断、重复或旧轮引用均明确拒绝。`reference-map.json`和`resolved-proposal.json`分别保存映射及程序恢复结果，原始`proposal.json`不覆盖，独立比较器重建映射校验。`rounds[].proposal_diagnostic`只记录阶段、字段位置、错误类型和固定业务约束，不含错误输入值。已知旧v1仍按原长哈希协议只读重放，不补字、不升级旧结论、不自动重试；新复测目录为`adaptive-iteration-v2`，命令见[短引用复测](evidence-evaluation-test/harness-adaptive-iteration-usage.md#7-长编号漏字修复后怎么复测)。原路径、命令、样本、权限和预算限制不放宽。

冻结候选实验管理：`campaign-run --source ... --output ... --max-requests ...`承接同一C下的已核验开发历史，默认只检查。2026-11-17起默认探索6份候选（最多10份），每题每组初测1次；新增`campaign-retest`按改善迹象筛前2份（最多3份），固定原候选各复测5次（最多10次），整批共享剩余额度与时限，不调用建议器。研究资格不等于推荐，研究锁禁止保留题。`campaign-retest-compare`独立重算，满足原严格门槛后才可正式`campaign-lock`并`campaign-confirm`；保留验收仍不反馈优化。已封存的开发复测批次可承接下一次探索，确认子目录禁止直接导入。默认总时限仍7200秒，显式可到28800秒，请求额度必须明确提供；不加live不调用模型。旧三候选协议及历史只读核验保持原规则。每轮冻结、封存、完整Gold、失败、回退、R035固定预检限制和安全门槛均保留，不因选优删题。启动与预算见[新操作步骤](evidence-evaluation-test/harness-exploration-retest-usage.md)，设计见[新方案](evidence-evaluation-test/harness-exploration-retest-plan.md)。无需重启API/worker，不修改env或正式Planner。

隔离配置修复：试验worker不再调用普通`.env`加载器；宿主经IPC交付固定假数据库地址、legacy设置及本次scratch内日志路径，业务组件导入前统一绑定。未知配置、真实密钥、越界日志路径等直接拒绝，不放开文件读取权限。保留首次受阻的`self-live-v1`，新实验使用`self-live-v2`；完整检查及live命令见[修复后复测](evidence-evaluation-test/harness-self-improvement-usage.md#9-env隔离问题修复后的复测)。普通API/worker配置、现有env及服务进程均不变。

建议器反馈解释改进：新实验采用`self-improvement-v2`及`patch-proposal-v2`，原`self-cycle/self-propose`命令不变。旧root-cause-feedback-v1先独立校验，再从原来源重建带安全任务评分的v2模型输入，不写回旧目录。任务对错与模型/隔离状态分别记录，历史明确区分提示策略与代码候选，合法NO_CHANGE仍可停止；矛盾依据明确拒绝且不重试。新实验输出改为`experiments/harness-v1/self-live-v3`，其余数据和预算沿用，具体命令见[建议器改进后复测](evidence-evaluation-test/harness-self-improvement-usage.md#10-建议器现在怎样区分没收益和没错误)。只读比较会重新核验新反馈、建议和历史；旧代码实验保留为旧版事实，不能按新版协议冒充验收。
