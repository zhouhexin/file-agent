# File Agent API Contract

本文定义 File Agent MVP 的 HTTP API 契约。项目定位以 `agent.md` 为准：`/chat` 是任务型文件智能体入口，`evidence-answer` 是一个 Skill，不是主入口。

## 1. General Rules

### 2026-09-22 累计表与宿主提取增量契约

- `POST /api/structured-datasets/from-excel` 增加可选 `layout={header_range,data_range}`，
  两区域列必须相同，表头最多40列/前100行，数据最多1000行；空布局保留简单表兼容行为。
  字段标签最多4000字符，create/append 支持最多40字段。
- get/resolve 返回冻结 `layout`；错误包括 `TARGET_EXCEL_LAYOUT_REQUIRED`、
  `TARGET_EXCEL_LAYOUT_INVALID`、`TARGET_EXCEL_DATA_RANGE_FULL`。
- export 返回 `excel_published`、`saved_to_server`、`confirmed_record_count`（新提交且通过校验的累计记录数）
  与 `base_record_count`，不能以旧模板记录证明本轮成功。
- MCP preview 增加 `confirmation_id`、`cached_result_digest`、`content_saved=false`；
  confirm 可用 `save_cached_result=true`，独立 `document_extraction_submit_cached(task_id,result_digest)`
  仍受服务器确认和来源校验。`content_saved=true` 只代表正文验收，不代表 Excel 已发布。

### 1.1 Base URL

```text
/api
```

### 1.2 Authentication

除注册、登录、健康检查，以及下文限定的公开文件能力链接、三个重复候选只读对比 GET 接口和
WorkBuddy 只读分类能力链接外，所有接口都需要 JWT。所有公开能力链接都必须携带服务端签名令牌；
它们不能作为登录 JWT 使用，也不授予写操作权限。

```http
Authorization: Bearer <access_token>
```

JWT payload 至少包含：

```json
{
  "user_id": "uuid",
  "role": "user"
}
```

### 1.3 Roles

```text
user:
- 使用 /chat
- 新建会话
- 发送文件工作指令
- 上传文件
- 查看自己的 UserTaskReceipt、文件结果、引用和 OperationPlan
- 确认自己的 OperationPlan
- 提交反馈

admin / ops:
- 查看 AgentRun、ToolInvocation 和 ChangeSet 审计
- 查看文件处理状态
- 触发重新解析/重新索引
- 处理反馈
- 配置模型
```

### 1.4 Error Envelope

MVP 可以直接返回业务 JSON，不强制包裹 `code/data`。错误统一返回：

```json
{
  "error": {
    "code": "BAD_REQUEST",
    "message": "Invalid request",
    "details": null,
    "request_id": "request-uuid"
  }
}
```

约束：

- `code` 是稳定的机器可读错误码；普通 HTTPException 未声明业务码时使用下方通用码。
- `message` 是可以展示给用户的安全信息，不得包含堆栈、服务器绝对路径、密钥或文件正文。
- `details` 可选，只保存字段校验或业务选择所需的结构化信息。
- `request_id` 与 `X-Request-ID` 响应头一致，供 admin/ops 关联 JSONL 日志。
- FastAPI 参数校验、认证失败、业务 HTTPException 和未捕获异常都必须使用该 Envelope，不再返回
  顶层 `detail`。前端滚动升级期间可以兼容旧 `detail`，完成部署后应移除兼容分支。

### 1.5 Common Error Codes

```text
400 BAD_REQUEST
401 UNAUTHORIZED
403 FORBIDDEN
404 NOT_FOUND
409 CONFLICT
422 VALIDATION_ERROR
500 INTERNAL_ERROR
```

## 2. Public APIs

### 2.1 Health

```text
GET /api/health
```

Response:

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

`knowledge_graph` 是可选增强状态。图谱关闭或不可用不会把 API 总体健康状态改为失败；启用后应根据
该字段诊断连接和 `neo4j-graphrag-python` 安装状态。

## 3. Auth APIs

### 3.1 Register

```text
POST /api/auth/register
```

Request:

```json
{
  "username": "zhangsan",
  "password": "password123",
  "display_name": "张三",
  "email": "zhangsan@example.com"
}
```

Response:

```json
{
  "id": "user-uuid",
  "username": "zhangsan",
  "email": "zhangsan@example.com",
  "display_name": "张三",
  "role": "user",
  "default_workspace_id": "workspace-uuid"
}
```

### 3.2 Login

```text
POST /api/auth/login
```

Request:

```json
{
  "username": "zhangsan",
  "password": "password123"
}
```

Response:

```json
{
  "access_token": "jwt-token",
  "token_type": "bearer",
  "user": {
    "id": "user-uuid",
    "username": "zhangsan",
    "email": "zhangsan@example.com",
    "display_name": "张三",
    "role": "user",
    "default_workspace_id": "workspace-uuid"
  }
}
```

### 3.3 Current User

```text
GET /api/auth/me
```

Response:

```json
{
  "id": "user-uuid",
  "username": "zhangsan",
  "email": "zhangsan@example.com",
  "display_name": "张三",
  "role": "user",
  "default_workspace_id": "workspace-uuid"
}
```

### 3.4 Logout

```text
POST /api/auth/logout
```

Current MVP status:

```text
not implemented yet; client can drop token locally
```

Response:

```json
{
  "ok": true
}
```

## 4. Workspace APIs

### 4.1 Get Default Workspace

```text
GET /api/workspace/default
```

Behavior:

```text
if current user has default_workspace_id, return it
otherwise create default workspace and workspace_members row
```

Response:

```json
{
  "id": "workspace-uuid",
  "name": "Default Workspace",
  "description": "",
  "is_default": true,
  "owner_id": "user-uuid",
  "stats": {
    "documents": 12,
    "ready_documents": 10,
    "open_feedback": 2
  },
  "llm_configured": true
}
```

## 5. Conversation APIs

### 5.1 List Conversations

```text
GET /api/conversations
```

Query:

```text
status=active
limit=50
cursor=可选
```

Response:

```json
{
  "items": [
    {
      "id": "conversation-uuid",
      "title": "资助材料整理",
      "status": "active",
      "created_at": "2026-06-24T08:00:00Z",
      "updated_at": "2026-06-24T08:10:00Z"
    }
  ],
  "next_cursor": null
}
```

### 5.2 Create Conversation

```text
POST /api/conversations
```

Request:

```json
{
  "title": "资助材料整理"
}
```

Response:

```json
{
  "id": "conversation-uuid",
  "workspace_id": "workspace-uuid",
  "title": "资助材料整理",
  "status": "active",
  "created_at": "2026-06-24T08:00:00Z",
  "updated_at": "2026-06-24T08:00:00Z"
}
```

### 5.3 Get Conversation

```text
GET /api/conversations/{conversation_id}
```

Status: implemented for authenticated user-owned conversations. The current response is optimized for frontend refresh recovery.

Response:

```json
{
  "id": "conversation-uuid",
  "user_id": "user-uuid",
  "title": "资助材料整理",
  "status": "active",
  "messages": [
    {
      "id": "message-uuid",
      "conversation_id": "conversation-uuid",
      "user_id": "user-uuid",
      "role": "user",
      "content": "帮我读取并分类这批文件。",
      "attachments": [
        {
          "document_id": "document-uuid",
          "filename": "材料.pdf",
          "content_type": "application/pdf",
          "size_bytes": 1024,
          "sha256": "sha256",
          "status": "USED_IN_MESSAGE",
          "ingest_status": "INGESTED",
          "deduplicated": false
        }
      ],
      "task_result": {
        "task_id": "opaque-task-uuid",
        "task_status": "completed",
        "response_type": "file_results",
        "operation_plan_id": null,
        "final_response": "已处理 1 个文件：...",
        "document_results": [],
        "managed_file_result": null,
        "rename_plan_result": null,
        "pending_job_ids": [],
        "pending_decisions": [],
        "references": [],
        "suggested_next_actions": ["继续查找相关文件", "询问文件中的具体内容"]
      }
    }
  ]
}
```

### 5.4 Update Conversation

```text
PUT /api/conversations/{conversation_id}
```

Request:

```json
{
  "title": "新的会话标题",
  "status": "active"
}
```

### 5.5 Send Message To Agent

```text
POST /api/conversations/{conversation_id}/messages
```

This is the primary `/chat` entrypoint.

Authentication:

```http
Authorization: Bearer <access_token>
```

Request:

```json
{
  "content": "帮我读取并分类刚上传的文件。",
  "attachments": [
    {
      "document_id": "document-uuid"
    }
  ]
}
```

Behavior:

```text
save user message
create agent_runs row
start LangGraph run
if LLM_ENABLED=true: call LLM to create structured UserIntentPlan
if uploaded file insights already exist: reuse document_insights through read-document-insights
if original text extraction is required: run extract-document-text and persist document_results in agent_runs.graph_state_json
if classification suggestions are produced: persist structured suggestions in document_classification_runs and document_category_suggestions
persist tool_invocations for ops/admin audit
project the internal run into UserTaskReceipt
return message and task_result without Skill, Tool, Planner, AgentRun or host path payloads
```

`tool_invocations.status` follows the structured Tool business result: `ok=false` or `status=FAILED` is persisted as `FAILED`.

Response:

```json
{
  "message": {
    "id": "message-uuid",
    "conversation_id": "conversation-uuid",
    "user_id": "user-uuid",
    "role": "user",
    "content": "帮我读取并分类刚上传的文件。",
    "attachments": [
      {
        "document_id": "document-uuid"
      }
    ]
  },
  "task_result": {
    "task_id": "opaque-task-uuid",
    "task_status": "completed",
    "response_type": "file_results",
    "final_response": "已处理 1 个文件，原始文件保持不变。",
    "processed_count": 1,
    "document_results": [],
    "managed_file_result": null,
    "rename_plan_result": null,
    "file_search_result": null,
    "trash_restore_result": null,
    "pending_job_ids": [],
    "operation_plan_id": null,
    "pending_decisions": [],
    "references": [],
    "suggested_next_actions": ["继续查找相关文件", "询问文件中的具体内容"],
    "presentation": null
  }
}
```

阶段一、阶段二开始，搜索、受管目录列举、文件读取、文件总结、证据回答和表格分析会同时返回
`presentation`。该字段是版本化的公共展示外壳；专用明细仍由 `file_search_result`、
`managed_file_result`、`document_results` 或 `evidence_answer_result` 提供，前端不得从
`presentation` 反推 Tool、物理路径或文件正文。

启用逐项证据报告时，`evidence_answer_result.missing_requirements` 可选地返回本次证据未支持的
要点名称数组。每个名称取自用户本轮原话。评估失败或缺失无法确认时可以省略该字段。

受管目录列举结果同时返回安全定位键和业务展示名称：

```json
{
  "managed_file_result": {
    "root_key": "school_files",
    "root_display_name": "学校文件库",
    "files": []
  }
}
```

`root_key` 仅用于后续受控预览或文件操作定位；普通用户界面的范围和目录标题应优先展示
`root_display_name`。两者都不得包含服务器物理路径。

未指定单一受管根目录、需要跨根目录列举时，`root_key` 为 `null`，
`root_display_name` 为“全部受管目录”；每个文件仍携带自己的安全 `root_key + relative_path`。

```json
{
  "presentation": {
    "schema_version": "file-task-receipt.v1",
    "task_kind": "SEARCH",
    "title": "文件查找结果",
    "phase": {
      "code": "COMPLETED",
      "label": "处理完成"
    },
    "request": {
      "target_label": "相关文件",
      "scope_label": "学校",
      "action_label": "查找相关文件",
      "conditions": [
        {
          "label": "主题",
          "value": "工作总结",
          "condition_type": "topic",
          "status": "APPLIED"
        }
      ]
    },
    "outcome": {
      "headline": "找到 8 个明确相关文件，另有 4 个可能相关文件",
      "total_count": 12,
      "completed_count": 8,
      "failed_count": 0,
      "needs_review_count": 4,
      "skipped_count": 0,
      "completeness": "COMPLETE"
    },
    "change_impact": {
      "originals_changed": false,
      "working_copies_changed": false,
      "derivatives_created": 0,
      "operation_executed": false,
      "message": "本次只进行了文件查找，原文件和工作副本均未改变。"
    },
    "notices": [],
    "next_actions": [
      {
        "id": "refine-search",
        "label": "继续筛选",
        "action_kind": "FILL_PROMPT",
        "prompt": "请按年份、单位或文件类型继续筛选这些结果",
        "target_ref": null,
        "requires_confirmation": false
      }
    ]
  }
}
```

`presentation` 的安全规则：

- 数量、范围、完整性和文件变化状态必须由后端确定性生成，不能由前端或 LLM 猜测。
- `FILL_PROMPT` 只允许把建议写入输入框，不得自动发送。
- `OPEN_FILE` 必须继续经过文件预览接口鉴权。
- 高风险文件动作仍只能由已持久化、已确认归属的 OperationPlan 执行。
- 没有 `presentation` 的历史消息继续按原有 `response_type` 展示。

When LLM is enabled and the user asks for uploaded-file summary or basic file information, the same endpoint may return:

```json
{
  "task_result": {
    "task_id": "opaque-task-uuid",
    "task_status": "completed",
    "response_type": "text",
    "final_response": "已读取 1 个文件的基础洞察：student.txt。"
  }
}
```

When LLM is enabled and the user asks to read original content, parse PDF/Excel, or OCR an image, the same endpoint may return:

Current `extract-document-text` supports `txt/md/csv/xls/xlsx/doc/docx/pdf/image`. Legacy `.doc/.xls` files are converted by LibreOffice into versioned persistent `CONVERTED_DOCX/CONVERTED_XLSX` artifacts before downstream parsers read them; valid artifacts are reused across extraction and spreadsheet tools without modifying the original file.

```json
{
  "task_result": {
    "task_id": "opaque-task-uuid",
    "task_status": "needs_attention",
    "response_type": "file_results",
    "final_response": "已处理 2 个文件：1 个完成，1 个失败。",
    "processed_count": 2,
    "document_results": [
      {
        "document_id": "document-uuid",
        "filename": "student.txt",
        "extraction_status": "COMPLETED",
        "page_count": 1,
        "char_count": 1200,
        "categories": [],
        "warnings": [],
        "errors": []
      }
    ]
  }
}
```

The per-file structured result is persisted in `agent_runs.graph_state_json.document_results` for run snapshot and receipt generation. Category suggestions are calculated from full `document_pages.text_content`, not the 300-character `text_preview`. Category suggestions are also persisted in `document_classification_runs` and `document_category_suggestions`; they remain suggestions and are not official `document_categories` until user confirmation. The same run creates a real `change_sets` row and `change_items` rows for `TEXT_EXTRACTED`, `DOCUMENT_PAGES_CREATED`, `CATEGORY_SUGGESTED`, and `DOCUMENT_PROCESSING_FAILED`. When an existing successful extraction is reused, ChangeSet records `TEXT_REUSED`, `DOCUMENT_PAGES_REUSED`, and `CATEGORY_SUGGESTION_REUSED`; users can force a new extraction by saying “重新解析 / 重新读取 / 重新处理 / 重跑”. Legacy Office conversion additionally records `DOCX_DERIVATIVE_CREATED/REUSED` or `XLSX_DERIVATIVE_CREATED/REUSED`. “重新解析” keeps a valid derivative, while “重新转换” sets both `force_reprocess` and `force_reconvert`.

```json
[
  {
    "document_id": "document-uuid",
    "filename": "student.txt",
    "extraction_status": "COMPLETED",
    "extractor": "plain-text",
    "page_count": 1,
    "char_count": 1200,
    "categories": [
      {
        "name": "学校/人事师资/职称",
        "category_path": ["学校", "人事师资", "职称"],
        "confidence": 0.72,
        "status": "SUGGESTED",
        "evidence": ["职称"],
        "evidence_items": [
          {
            "type": "text_quote",
            "page_number": 1,
            "sheet_name": null,
            "quote": "本文件涉及教师职称申报材料。",
            "signals": ["职称"],
            "source": "rule"
          }
        ],
        "taxonomy_key": "school_file_classification",
        "taxonomy_version": "2026-07-v3"
      },
      {
        "name": "学校/党委相关/干部工作",
        "category_path": ["学校", "党委相关", "干部工作"],
        "confidence": 0.7,
        "status": "SUGGESTED",
        "evidence": ["干部工作"],
        "evidence_items": [
          {
            "type": "text_quote",
            "page_number": 1,
            "sheet_name": null,
            "quote": "材料同时包含干部工作和会议纪要。",
            "signals": ["干部工作"],
            "source": "rule"
          }
        ],
        "taxonomy_key": "school_file_classification",
        "taxonomy_version": "2026-07-v3"
      }
    ],
    "warnings": [],
    "errors": []
  },
  {
    "document_id": "document-uuid-2",
    "filename": "broken.pdf",
    "extraction_status": "FAILED",
    "extractor": "extract-document-text",
    "page_count": 0,
    "char_count": 0,
    "categories": [],
    "warnings": [],
    "errors": [
      {
        "code": "TOOL_EXECUTION_FAILED",
        "message": "不支持的文件类型"
      }
    ]
  }
]
```

Errors:

```text
403 not owner
404 conversation not found
422 invalid attachment document ids
```

## 6. AgentRun APIs

本节接口属于内部运行审计面，只允许 `ops` 和 `admin` 访问。普通用户消息接口只返回
`task_result` 用户任务投影，不返回 Planner、Skill、ToolInvocation 或原始 Tool 输出。

### 6.1 Get AgentRun

```text
GET /api/agent-runs/{agent_run_id}
```

Response:

```json
{
  "agent_run_id": "agent-run-uuid",
  "conversation_id": "conversation-uuid",
  "user_id": "user-uuid",
  "message_id": "message-uuid",
  "intent": "CLASSIFY_FILES",
  "status": "COMPLETED",
  "selected_skills": ["chat-intake", "document-text-extract", "document-classification", "change-report"],
  "tool_plan": {
    "intent": "CLASSIFY_FILES",
    "user_goal": "读取并分类刚上传的文件",
    "steps": [
      {
        "step_id": "step-extract-1",
        "skill": "document-text-extract",
        "tool_name": "extract-document-text",
        "requires_confirmation": false,
        "risk_level": "low",
        "expected_outputs": ["document_pages", "extraction_run"]
      }
    ]
  },
  "tool_results": [],
  "tool_invocations": [],
  "changeset_id": "changeset-uuid",
  "operation_plan_id": null,
  "final_response": "已处理 3 个文件，原件未变更。",
  "errors": []
}
```

### 6.2 List Agent Tools

```text
GET /api/agent/tools
```

Response:

```json
{
  "tools": [
    {
      "name": "extract-document-text",
      "description": "解析文件并持久化当前版本页面文本和结构",
      "side_effects": true,
      "requires_confirmation": false,
      "allowed_roles": ["user", "ops", "admin"],
      "writes": ["document_pages", "artifacts", "change_items"]
    },
    {
      "name": "confirmed-file-action",
      "description": "执行已确认的改名、移动、复制、导出等动作",
      "side_effects": true,
      "requires_confirmation": true,
      "allowed_roles": ["user", "ops", "admin"],
      "writes": ["documents", "artifacts", "change_items"]
    }
  ]
}
```

MVP Tool names:

```text
chunk-build
read-document-insights
read-document-classifications
read-original-file
extract-document-text
hybrid-search
evidence-answer
classification-decision
working-copy-action-plan-create
confirmed-file-action
feedback-record
managed-root-scan
```

### 6.3 List Tool Invocations

```text
GET /api/agent-runs/{agent_run_id}/tool-invocations
```

Response:

```json
{
  "tool_invocations": [
    {
      "id": "tool-invocation-uuid",
      "tool_name": "extract-document-text",
      "status": "COMPLETED",
      "input_json": {
        "document_id": "document-uuid"
      },
      "output_json": {
        "pages": 3
      },
      "changeset_id": "changeset-uuid",
      "operation_plan_id": null
    }
  ]
}
```

## 7. Document APIs

### 7.1 List Documents

```text
GET /api/documents
```

Query:

```text
conversation_id=可选
status=可选
limit=50
cursor=可选
```

Response:

```json
{
  "items": [
    {
      "id": "document-uuid",
      "title": "国家励志奖学金申请表.pdf",
      "original_filename": "国家励志奖学金申请表.pdf",
      "file_ext": "pdf",
      "mime_type": "application/pdf",
      "size_bytes": 102400,
      "status": "READY",
      "conversation_id": "conversation-uuid",
      "created_at": "2026-06-24T08:00:00Z"
    }
  ],
  "next_cursor": null
}
```

### 7.2 Upload Document

```text
POST /api/files/upload
```

Content-Type:

```text
multipart/form-data
```

Form fields:

```text
file: required
```

Current MVP behavior:

```text
accept any uploaded file
format whitelist and virus scanning will be added in later ingest phase
```

Behavior:

```text
save original file to FILE_STORAGE_ROOT
create documents row
create file_objects row
return document id for message attachments
file remains deletable until it is sent in a conversation message
Document-level reuse only applies to an identical, same-name, status=UPLOADED draft
same content with a different name, a locked Document, or a managed snapshot creates a new draft Document
physical content may still be deduplicated through a shared FileObject
```

Response:

```json
{
  "document_id": "document-uuid",
  "filename": "国家励志奖学金申请表.pdf",
  "content_type": "application/pdf",
  "size_bytes": 102400,
  "sha256": "hex-sha256",
  "status": "UPLOADED",
  "ingest_status": "INGESTED",
  "deduplicated": false
}
```

### 7.3 Read Uploaded Document Content

```text
GET /api/files/{document_id}/content
```

Current behavior:

```text
requires authenticated request
document_id must exist and Document.user_id must match the current user
returns original file stream from FILE_STORAGE_ROOT
used by frontend attachment click-to-preview/download
```

Response:

```text
200 original file stream
Content-Type = document.content_type
Content-Disposition = attachment filename
```

### 7.4 Delete Uploaded Document

```text
DELETE /api/files/{document_id}
```

Behavior:

```text
only owner can delete
only status=UPLOADED can be deleted
delete file_objects row
delete local storage file
delete documents row
return 409 if document already entered a message
shared physical content is removed only when no other FileObject references the same storage path
```

Response:

```json
{
  "deleted": true
}
```

### 7.4 Get Document

```text
GET /api/documents/{document_id}
```

Response:

```json
{
  "id": "document-uuid",
  "title": "国家励志奖学金申请表.pdf",
  "original_filename": "国家励志奖学金申请表.pdf",
  "file_ext": "pdf",
  "mime_type": "application/pdf",
  "size_bytes": 102400,
  "status": "READY",
  "conversation_id": "conversation-uuid",
  "versions": [
    {
      "id": "version-uuid",
      "version_no": 1,
      "parse_status": "COMPLETED",
      "created_at": "2026-06-24T08:00:00Z"
    }
  ],
  "artifacts": [
    {
      "id": "artifact-uuid",
      "artifact_type": "EXTRACTED_TEXT",
      "mime_type": "application/json"
    }
  ]
}
```

### 7.4 Download Document

```text
GET /api/documents/{document_id}/download
```

Response:

```text
binary file stream
```

### 7.5 List Document Chunks

```text
GET /api/documents/{document_id}/chunks
```

Response:

```json
{
  "document_id": "document-uuid",
  "document_version_id": "version-uuid",
  "status": "COMPLETED",
  "embedding_status": "DISABLED",
  "chunk_count": 1,
  "evidence_count": 1,
  "chunks": [
    {
      "chunk_id": "chunk-uuid",
      "chunk_index": 0,
      "chunk_type": "page",
      "char_count": 31,
      "token_count": 12,
      "page_start": 1,
      "page_end": 1,
      "sheet_name": null,
      "cell_range": null,
      "evidence_count": 1
    }
  ]
}
```

该接口只返回当前用户文档的安全定位元数据。`text_content`、`search_text`、`search_vector`、
`embedding` 和服务器路径不属于普通用户响应；完整 quote 只能在后续 EvidenceValidator 校验后作为回答引用
展示。没有索引时返回 `status=NOT_INDEXED` 和空 `chunks`，不能伪造索引成功。

### 7.6 Get Document Lineage

```text
GET /api/documents/{document_id}/lineage
```

Response:

```json
{
  "document_id": "document-uuid",
  "versions": [
    {
      "id": "version-uuid",
      "version_no": 1,
      "storage_key": "originals/document/version/original.pdf"
    }
  ],
  "artifacts": [
    {
      "id": "artifact-uuid",
      "artifact_type": "EXTRACTED_TEXT",
      "derived_from_version_id": "version-uuid"
    }
  ],
  "relations": []
}
```

## 8. Search API

### 8.1 CPU-only Two-stage File Search

```text
POST /api/search
```

Request:

```json
{
  "query": "贫困生补助怎么申请？",
  "conversation_id": null,
  "attachment_document_ids": [],
  "top_k": 8
}
```

Behavior:

```text
parse query with Jieba and deterministic rules
resolve L0 current attachments / L1 conversation files / L4 active workspace files on the server
recall a bounded set of current working copies from document_search_profiles
use PostgreSQL simple GIN as primary lexical recall; use normalized filename pg_trgm only as bounded fallback
when document recall is insufficient, make one bounded document_chunks lexical fallback recall
search chunks only inside the bounded candidate versions, then validate Evidence and permissions
merge deterministically and return user-safe file cards
```

聊天入口识别出“机构范围 × 文件主题”等双条件交集检索时，两个条件必须各自完成
无文件数量上限的受控召回后再按稳定文件 ID 求交集，不能先各截取 30 份候选。
这不取消普通单条件检索的候选上限，也不取消 Chunk 详情/证据限制；交集结果超过
20 份时仍返回结果数量确认卡，用户确认“全部展示”后才展示完整文件列表。

`hybrid-search` 可选接收严格 `semantic_plan`。LLM 只能声明完整 `core_topics`、明确机构短语、
机构层级偏好和分组字段；后端必须逐项执行完整短语召回，并对所有必需条件求文件级交集。
任何摘要降级仍需验证完整受保护短语，不得用 n-gram 中的“工作”等局部词替代“工作总结”。
结构化计划触发的完整短语检索同样在最终交集或结果整理前保留完整文件级候选集合。

Response:

```json
{
  "query": "贫困生补助怎么申请？",
  "total_returned": 1,
  "partial": false,
  "search_completeness": {
    "status": "COMPLETE",
    "can_claim_complete": true,
    "scope_label": "当前共享工作区全部活动文件",
    "eligible_file_count": 36,
    "ready_file_count": 36,
    "pending_file_count": 0,
    "failed_file_count": 0,
    "candidate_limit_reached": false,
    "message": "已完成当前共享工作区全部活动文件中 36 份活动文件的检索；当前条件下结果已找全。"
  },
  "user_message": "",
  "files": [
    {
      "document_id": "document-uuid",
      "document_version_id": "version-uuid",
      "filename": "2025年资助政策.pdf",
      "category_path": ["学生工作", "资助"],
      "overview": "资助申请的材料与时间说明。",
      "match_reasons": ["文件名命中：2025年资助政策.pdf", "原文 Chunk 命中查询词"],
      "match_location": {"page_number": 2, "sheet_name": null, "cell_range": null},
      "evidence_preview": "申请国家助学金需要提交申请表和相关证明材料。",
      "preview_url": "/api/public/file-access/{signed-token}/preview",
      "download_url": "/api/public/file-access/{signed-token}/download"
    }
  ]
}
```

此接口和聊天入口均不调用 embedding、GPU、LLM、Graph 或文件系统扫描；不会返回 Chunk 正文、
`search_text`、内部路径、SQL 分数或 Tool/Skill 载荷。`attachment_document_ids` 仅作为后端再次
鉴权的稳定 ID 输入，`top_k` 范围为 1–20。

当结果已经存在 `ACTIVE` 工作副本且 `can_open != false` 时，响应同时返回相对
`preview_url` 和 `download_url`。二者是签名的只读能力链接，不包含物理路径、不依赖浏览器登录，
也不设置到期时间；只有工作副本仍为 `ACTIVE`、当前版本存在且物理内容可读时才能打开。
`JWT_SECRET_KEY` 轮换、工作副本进入回收站/删除或内容记录失效后，旧链接停止可用。
受管源命中但工作副本仍在物化时不得提前签发链接。

公开读取接口：

```text
GET /api/public/file-access/{signed_token}/preview
GET /api/public/file-access/{signed_token}/download
```

PDF、图片和纯文本由浏览器内联预览；Word 与 Excel 使用当前版本已经持久化的解析结果生成只读
HTML 预览。没有解析结果或格式不支持时仍返回可打开的说明页和下载入口，不触发同步解析。

`search_completeness` 由后端根据实际检索范围和当前索引状态计算，前端不得根据返回文件数量自行
推断“已找全”。`COMPLETE` 只表示当前唯一范围、检索条件和索引能力下不存在已知缺口；`PROCESSING`
表示有活动文件尚在准备检索，`PARTIAL` 表示索引降级、失败或候选上限导致结果可能不完整，
`UNVERIFIABLE` 表示附件或查找范围尚未被唯一确认。它不代表系统能够证明所有业务语义上的相关文件。

### 8.2 File Search Clarification

```text
GET  /api/file-search/clarifications/{clarification_id}
POST /api/file-search/clarifications/{clarification_id}/resolve
```

当原短语、同义完整短语或宽泛主题产生不同候选集合时，聊天入口先返回选择卡。前端只能提交
后端签发的 `option_id`；自定义短语最多 30 个字符，不能直接提交 Tool 参数或短语数组。后端必须
校验当前用户、状态和过期时间，同一选择重复提交时复用首次生成的消息与 AgentRun，不得重复回答。
GET 接口用于页面刷新后恢复最新状态，已解决或已过期的卡片不得重新显示为待选择。

## 9. Evidence Answer Skill API

### 9.1 Ask Evidence-Backed Question

```text
POST /api/conversations/{conversation_id}/evidence-answer
```

Request:

```json
{
  "question": "国家励志奖学金申请流程是什么？",
  "attachment_document_ids": []
}
```

Behavior:

```text
create or reuse AgentRun depending on caller
retrieve relevant chunks
call chat model using evidence-answer Skill
save qa_answers
save answer_references
reuse the AgentRun user-task projection instead of inserting a duplicate assistant message
return answer, compact file references, and safe excerpts of the evidence actually cited by the final answer
```

Response:

```json
{
  "message": {
    "id": "user-message-uuid",
    "role": "user",
    "content": "国家励志奖学金申请流程是什么？"
  },
  "task_result": {
    "task_id": "agent-run-uuid",
    "task_status": "completed",
    "response_type": "evidence_answer",
    "final_response": "申请流程包括提交申请表、学院审核和学校复核。",
    "evidence_answer_result": {
      "answer_id": "answer-uuid",
      "status": "COMPLETED",
      "answer": "申请流程包括提交申请表、学院审核和学校复核。",
      "files": [
        {
          "document_id": "document-uuid",
          "document_version_id": "version-uuid",
          "working_copy_id": "working-copy-uuid",
          "filename": "国家励志奖学金申请表.pdf",
          "category_labels": ["奖助学金 / 国家励志奖学金"],
          "reference_indexes": [1],
          "availability": "AVAILABLE",
          "availability_message": "文件可用",
          "can_open": true,
          "can_restore": false,
          "evidence_items": [
            {
              "quote": "申请人应提交国家励志奖学金申请表，并由学院审核后报送学校。",
              "page_number": 2,
              "sheet_name": null,
              "cell_range": null
            }
          ]
        }
      ],
      "limitations": [],
      "cached": false
    }
  }
}
```

`evidence_items` 只包含本次最终结论已经写入 `answer_references` 的受限原文片段，供普通用户
核对答案。每项最多 320 个字符；只允许返回 `quote`、`page_number`、`sheet_name` 和 `cell_range`，
不得返回 EvidenceSpan/Chunk ID、内部检索分数、文件系统路径或未被最终结论引用的召回正文。

完整 Evidence quote、Chunk ID、内部检索分数和完整正文保存在数据库引用与文件预览中，不在普通聊天
消息载荷重复返回；普通回执只返回受限片段及必要的页码、工作表或单元格定位。精确文件名命中回收站时返回 `trash_restore_selection`；同名不同内容候选返回
持久化 `file_selection`，用户提交后端签发的 `option_id` 后才继续回答。加载历史会话时后端重新
投影引用文件当前状态；已进入回收站的文件返回 `availability=TRASHED`、`can_open=false`，前端不得
继续打开旧正文。

No evidence response:

```json
{
  "message": {
    "id": "user-message-uuid",
    "role": "user"
  },
  "task_result": {
    "task_status": "needs_attention",
    "response_type": "evidence_answer",
    "final_response": "没有找到能够支持回答的原文证据。",
    "evidence_answer_result": {
      "answer_id": null,
      "status": "NO_EVIDENCE",
      "answer": "没有找到能够支持回答的原文证据。",
      "files": [],
      "limitations": [],
      "cached": false
    }
  }
}
```

### 9.2 Compatibility Alias

```text
POST /api/conversations/{conversation_id}/qa
```

This endpoint may call the same implementation as `evidence-answer` for backward compatibility. New frontend code must use `/messages` or `/evidence-answer`.

## 10. ChangeSet APIs

### 10.1 Get ChangeSet

```text
GET /api/changesets/{changeset_id}
```

该接口属于内部审计面，只允许 `ops`、`admin` 访问；普通用户通过消息中的 `task_result` 查看任务回执。

Response:

```json
{
  "id": "changeset-uuid",
  "conversation_id": "conversation-uuid",
  "agent_run_id": "agent-run-uuid",
  "user_id": "user-uuid",
  "status": "COMPLETED",
  "summary": "已处理 1 个文件，生成 3 项变更记录。",
  "created_at": "2026-06-28T08:00:00Z",
  "updated_at": "2026-06-28T08:00:00Z",
  "items": [
    {
      "id": "change-item-uuid",
      "target_type": "document",
      "target_id": null,
      "target_document_id": "document-uuid",
      "change_type": "CATEGORY_SUGGESTED",
      "before_value_json": {},
      "after_value_json": {
        "category_name": "学校/人事师资/职称",
        "confidence": 0.72,
        "status": "SUGGESTED"
      },
      "source": "rule",
      "confidence": 0.72,
      "evidence_json": {
        "evidence": ["职称"],
        "evidence_items": [
          {
            "type": "text_quote",
            "page_number": 1,
            "sheet_name": null,
            "quote": "本文件涉及教师职称申报材料。",
            "signals": ["职称"],
            "source": "rule"
          }
        ],
        "taxonomy_key": "school_file_classification",
        "taxonomy_version": "2026-07-v3"
      },
      "execution_status": "COMPLETED",
      "created_at": "2026-06-28T08:00:00Z"
    }
  ]
}
```

## 11. OperationPlan APIs

### 11.1 Create OperationPlan

```text
POST /api/operations/plans
```

Request:

```json
{
  "conversation_id": "conversation-uuid",
  "operation_type": "MOVE_WORKING_COPIES",
  "reason": "生成标准化文件名建议",
  "items": [
    {
      "working_copy_id": "working-copy-uuid",
      "after": {
        "relative_path": "奖助学金/2025-计算机学院-张三-国家励志奖学金申请表.pdf"
      }
    }
  ]
}
```

Response:

```json
{
  "id": "operation-plan-uuid",
  "status": "WAITING_CONFIRMATION",
  "operation_type": "MOVE_WORKING_COPIES",
  "requires_confirmation": true,
  "risk_level": "medium",
  "items": [
    {
      "document_id": "working-copy-document-uuid",
      "working_copy_id": "working-copy-uuid",
      "before": {
        "filename": "奖学金申请表张三.pdf"
      },
      "after": {
        "filename": "2025-计算机学院-张三-国家励志奖学金申请表.pdf"
      },
      "execution_status": "PLANNED"
    }
  ]
}
```

`RENAME_FILES` and `RENAME_UPLOADED_FILES` are retired operation types and cannot be created or confirmed.
Rename suggestions are generated by the controlled `generate-rename-suggestions` Tool as
`RENAME_WORKING_COPIES`. Generic plans accept only the working-copy operation whitelist and a stable
`working_copy_id`; the server fills the authoritative before path, current version and SHA-256.

### 11.2 Get OperationPlan

```text
GET /api/operations/plans/{plan_id}
```

### 11.3 Confirm OperationPlan

```text
POST /api/operations/plans/{plan_id}/confirm
```

Request:

```json
{
  "confirmation": "确认执行"
}
```

Behavior:

```text
validate owner
validate plan status is PLANNED or WAITING_CONFIRMATION
validate operation type has a controlled executor
record confirmation text
execute only RENAME_WORKING_COPIES, MOVE_WORKING_COPIES, TRASH_WORKING_COPIES, or RESTORE_WORKING_COPIES through the working-copy executor
write confirmed-file-action ToolInvocation, ChangeSet, per-file success/failure, and final plan status
verify the current working-copy path, DocumentVersion, and SHA-256 before every item
reject retired or unsupported operation types with 409 and keep the plan waiting
```

Response:

```json
{
  "id": "operation-plan-uuid",
  "status": "EXECUTED",
  "changeset_id": "changeset-uuid",
  "result": {
    "executor": "working-copy",
    "status": "EXECUTED",
    "matched_count": 1,
    "completed_count": 1,
    "failed_count": 0,
    "items": [
      {
        "working_copy_id": "working-copy-uuid",
        "before_relative_path": "扫描件.txt",
        "after_relative_path": "2026_春季学生活动总结.txt",
        "status": "COMPLETED"
      }
    ]
  }
}
```

## 12. Feedback APIs

### 12.1 Submit Feedback

```text
POST /api/feedback
```

Request:

```json
{
  "target_type": "ANSWER",
  "target_id": "answer-uuid",
  "feedback_type": "WRONG_ANSWER",
  "comment": "这个答案引用的材料不支持结论。"
}
```

Valid target types:

```text
ANSWER
REFERENCE
CHUNK
DOCUMENT
CHANGESET
OPERATION_PLAN
WIKI_PAGE
```

Response:

```json
{
  "id": "feedback-uuid",
  "target_type": "ANSWER",
  "target_id": "answer-uuid",
  "feedback_type": "WRONG_ANSWER",
  "comment": "这个答案引用的材料不支持结论。",
  "status": "OPEN",
  "created_at": "2026-06-24T08:30:00Z"
}
```

## 13. Admin Document APIs

### 13.1 List Admin Documents

```text
GET /api/admin/documents
```

Response:

```json
{
  "items": [
    {
      "id": "document-uuid",
      "title": "国家励志奖学金申请表.pdf",
      "owner": {
        "id": "user-uuid",
        "display_name": "张三"
      },
      "conversation_id": "conversation-uuid",
      "status": "READY",
      "parse_status": "COMPLETED",
      "chunk_count": 12,
      "last_changeset_id": "changeset-uuid",
      "last_job": {
        "id": "job-uuid",
        "status": "COMPLETED",
        "error_message": ""
      },
      "created_at": "2026-06-24T08:00:00Z"
    }
  ],
  "next_cursor": null
}
```

### 13.2 Reprocess Document

```text
POST /api/admin/documents/{document_id}/reprocess
```

Behavior:

```text
create processing job
set document status PROCESSING
parse again
chunk again
embed again
create ChangeSet
update document status
```

Response:

```json
{
  "job_id": "job-uuid",
  "document_id": "document-uuid",
  "status": "PENDING"
}
```

## 14. Job APIs

### 14.1 Get Job

```text
GET /api/jobs/{job_id}
```

### 14.2 List Job Events

```text
GET /api/jobs/{job_id}/events
```

## 15. Admin Feedback APIs

### 15.1 List Feedback

```text
GET /api/admin/feedback
```

### 15.2 Get Feedback

```text
GET /api/admin/feedback/{feedback_id}
```

### 15.3 Resolve Feedback

```text
POST /api/admin/feedback/{feedback_id}/resolve
```

### 15.4 Reprocess Related Document

```text
POST /api/admin/feedback/{feedback_id}/reprocess-document
```

## 16. Admin LLM Settings APIs

### 16.1 Get LLM Settings

```text
GET /api/admin/settings/llm
```

Response:

```json
{
  "id": "settings-uuid",
  "provider": "openai_compatible",
  "api_url": "https://api.example.com/v1",
  "api_key_masked": "sk-****1234",
  "chat_model": "gpt-4o-mini",
  "embedding_model": "text-embedding-3-small",
  "embedding_dim": 1536,
  "is_active": true,
  "updated_at": "2026-06-24T08:00:00Z"
}
```

### 16.2 Update LLM Settings

```text
PUT /api/admin/settings/llm
```

Rules:

```text
api_key must be encrypted before saving
api_key must not be returned in plain text
changing embedding_dim after chunks exist requires admin confirmation
external model use for file content must be explicit
```

## 17. Frontend Route Mapping

```text
/login
  uses POST /api/auth/login

/chat
  uses GET /api/workspace/default
  uses GET/POST/PUT /api/conversations
  uses POST /api/conversations/{conversation_id}/messages
  uses POST /api/conversations/{conversation_id}/documents/upload
  uses GET /api/agent/tools
  uses GET /api/agent-runs/{agent_run_id}
  uses GET /api/agent-runs/{agent_run_id}/tool-invocations
  uses GET /api/changesets/{changeset_id}
  uses POST /api/conversations/{conversation_id}/evidence-answer
  uses POST /api/operations/plans
  uses GET /api/operations/plans/{plan_id}
  uses POST /api/operations/plans/{plan_id}/confirm
  uses POST /api/feedback
  uses POST /api/classification/suggestions/{suggestion_id}/feedback
  uses GET /api/classification/feedback/summary

/admin/documents
  uses GET /api/admin/documents
  uses GET /api/jobs/{job_id}
  uses GET /api/jobs/{job_id}/events
  uses POST /api/admin/documents/{document_id}/reprocess

/admin/feedback
  uses GET /api/admin/feedback
  uses GET /api/admin/feedback/{feedback_id}
  uses POST /api/admin/feedback/{feedback_id}/resolve
  uses POST /api/admin/feedback/{feedback_id}/reprocess-document

/admin/settings/llm
  uses GET /api/admin/settings/llm
  uses PUT /api/admin/settings/llm
```

## 18. Permission Matrix

| API | user | ops | admin |
|---|---:|---:|---:|
| `GET /api/workspace/default` | yes | yes | yes |
| `GET/POST/PUT /api/conversations` | yes | yes | yes |
| `POST /api/conversations/{id}/messages` | yes | yes | yes |
| `GET /api/agent/tools` | no | yes | yes |
| `POST /api/conversations/{id}/documents/upload` | yes | yes | yes |
| `GET /api/agent-runs/{id}` | no | yes | yes |
| `GET /api/agent-runs/{id}/tool-invocations` | no | yes | yes |
| `GET /api/documents` | yes | yes | yes |
| `POST /api/search` | yes | yes | yes |
| `GET /api/public/file-access/{token}/preview` | signed public link | signed public link | signed public link |
| `GET /api/public/file-access/{token}/download` | signed public link | signed public link | signed public link |
| `POST /api/conversations/{id}/evidence-answer` | yes | yes | yes |
| `POST /api/operations/plans` | yes | yes | yes |
| `POST /api/operations/plans/{id}/confirm` | owner | yes | yes |
| `GET /api/changesets/{id}` | no | yes | yes |
| `POST /api/feedback` | yes | yes | yes |
| `POST /api/classification/suggestions/{id}/feedback` | owner run | owner run | owner run |
| `GET /api/classification/feedback/summary` | own | own | own |
| `GET /api/admin/documents` | no | yes | yes |
| `POST /api/admin/documents/{id}/reprocess` | no | yes | yes |
| `GET /api/admin/feedback` | no | yes | yes |
| `POST /api/admin/feedback/{id}/resolve` | no | yes | yes |
| `GET/PUT /api/admin/settings/llm` | no | yes | yes |
| `GET /api/admin/capability-suggestions` | no | yes | yes |
| `POST /api/admin/capability-suggestions/{id}/review` | no | review | review/accept |
| `GET /api/admin/planner-shadow/metrics` | no | yes | yes |

## 19. Three-tier File Lifecycle APIs

上传接口返回 `202 Accepted`，并包含 `upload_document_version_id`、`duplicate_review_id`、
`archive_status=STAGED` 和 `duplicate_review_status=STAGED`；`filesystem_job_id` 此时为 `null`。
选择附件只落暂存，不得创建查重、归档、解析、分类或重命名任务。文件夹是前端选取方式，
浏览器提供的目录相对路径不提交也不保存到后端。

```text
GET  /api/uploads/{upload_version_id}/duplicate-review
POST /api/uploads/{upload_version_id}/duplicate-review/decision
POST /api/uploads/{upload_version_id}/process
GET  /api/uploads/{upload_version_id}/archive-status
GET  /api/conversations/{conversation_id}/upload-archive-statuses
GET  /api/jobs/{job_id}
GET  /api/jobs/{job_id}/events

GET  /api/working-copies
GET  /api/working-copies/{working_copy_id}
GET  /api/working-copies/{working_copy_id}/download
GET  /api/public/file-access/{signed_token}/preview
GET  /api/public/file-access/{signed_token}/download
GET  /api/working-copies/{working_copy_id}/lineage
GET  /api/working-copies/{working_copy_id}/versions
GET  /api/working-copies/{working_copy_id}/path-records

GET  /api/trash-entries
POST /api/trash-entries/{trash_entry_id}/restore-plan
```

`GET /api/uploads/{upload_version_id}/archive-status` 是上传后默认处理流程的逐文件状态与结果投影。
除归档和工作副本标识外，响应必须包含 `document_id`、`original_filename`、`renamed_filename`、
`processing_status`、`rename_status`、`classification_status`、`categories`、
`organization_status`、`review_reasons` 和 `pending_decision`。`categories` 同时保留可定位
`evidence_items` 和现有分类卡使用的 `evidence` 摘要。终态为 `COMPLETED`、`NEEDS_REVIEW` 或
`FAILED`；处于终态时，分类或命名子状态不得继续返回 `PROCESSING`。

`GET /api/conversations/{conversation_id}/upload-archive-statuses` 用于聊天页刷新后恢复当前会话中
已经启动的上传整理回执。接口只返回当前用户、当前会话绑定的上传版本的业务状态列表，跳过仍停留在
`STAGED` 或已经取消的条目，不返回 `SYSTEM_AUDIT` 消息、服务器物理路径或内部任务载荷。前端可依据
返回的 `processing_status` 继续轮询，终态结果必须与单文件 `archive-status` 保持相同字段语义。

单文件、多文件和文件夹上传均由前端按本次选择建立同一种暂存批次。只有用户点击发送后，前端才
逐文件调用幂等的 `POST /api/uploads/{upload_version_id}/process`；单项启动失败不影响同批其他
文件。取得 `filesystem_job_id` 后再开始轮询查重和归档状态。空文字发送只启动默认处理并展示
批次回执；存在用户文字时，必须在附件查重及默认处理结束后再提交原始用户任务，避免提前锁定上传
文档而破坏重复文件决策边界。上传本身不创建或发送隐式聊天任务消息。

真实容器校验通过的上传图片采用固定首次组织规则：单张和批量图片都不识别具体学院，直接按
`学院/{YYYY}` 发布工作副本；年份按 `Asia/Shanghai` 的原上传时间计算。同一年的图片
复用同一年份目录，同名图片由后端在该目录内分配版本后缀，禁止覆盖。该规则只改变工作副本和
活动主分类投影，不修改不可变归档原件及 `documents.original_filename`；非图片继续使用正文证据
分类规则。

普通文件检索只读取 `ACTIVE` 工作副本。只有用户消息明确包含带扩展名的完整文件名，且不存在
同名活动副本时，消息接口才可以返回 `response_type=trash_restore_selection`。对应
`trash_restore_result` 逐条返回当前用户可恢复的回收站候选；同名、同版本或同内容哈希候选不得
合并或预选，前端必须使用单选卡取得用户选择后，才可调用恢复计划和确认接口。

上传查重范围包含共享工作区中的 `ACTIVE` 工作副本，以及当前受管文件索引中尚未同步或物化成工作副本的
文件。后者可以作为精确哈希、同名或近似内容候选，但在真正提供“使用现有文件”前，后端必须先确认其可
读取状态并按需物化规范工作副本。`TRASHED` 工作副本及其对应的已删除文件不得参与上传查重；如果相同内容
只存在于回收站，本次上传直接按新文件继续归档和导入，不展示重复确认卡，也不自动恢复或合并已删除文件。
回收站候选只能由用户明确输入带扩展名的完整文件名后进入独立恢复选择流程。

重复候选是活动共享工作副本时，响应通过 `existing_working_copy_id`、`existing_document_id` 和脱敏
`summary` 提供当前文件名与逻辑路径；所有用户均可读取该共享文件并选择“使用现有文件”。候选是尚未
物化的当前受管文件时，`existing_*` 为空，`summary` 只提供受控预览所需的 `managed_root_key`、
`managed_relative_path` 和当前文件名，前端可以调用既有 `GET /api/managed-files/preview` 对比查看，
但不得直接提交“使用现有文件”。上传侧继续使用 `GET /api/files/{document_id}/content`；已有正文页的
Office 文件可以复用 `GET /api/files/{document_id}/preview`，没有正文页时必须明确降级，不能伪造预览。
查重对比中的 `.docx` 可以在不超过 20 MB 时使用前端 `docx-preview` 本地渲染；必须放入禁止脚本、网络、
外部 frame 和 object 的沙箱，并移除超链接与非 `data:`/`blob:` 图片来源。`.doc`、`.docm` 和超限 DOCX
不得进入该本地解析路径。

查重对比中的 `.xlsx` 可以在不超过 25 MB 时使用前端 `exceljs` Web Worker 本地结构化解析。预览必须
保留 Sheet、真实行列坐标、公式与缓存结果的区别、数字格式和合并区域；不得执行公式、宏、外部链接或
数据连接。浏览器本地结果只用于用户判断，不能写入 `AgentGraphState` 或替代后端持久化证据。

已完成后台解析的 Excel 可以使用以下只读分页接口读取持久化单元格事实：

```text
GET /api/files/{document_id}/spreadsheet-preview
    ?sheet_name=汇总&row_offset=0&row_limit=100&column_offset=0&column_limit=50
```

接口沿用文件预览访问控制，返回工作表摘要、当前区域单元格、合并范围、隐藏行列、冻结窗格和明确的
截断提示，不返回存储绝对路径。`row_limit` 最大 200，`column_limit` 最大 100。

工作副本高风险计划使用 `RENAME_WORKING_COPIES`、`MOVE_WORKING_COPIES`、`TRASH_WORKING_COPIES` 和 `RESTORE_WORKING_COPIES`。创建请求只能提交 `working_copy_id` 和目标逻辑字段，后端必须从数据库重建 before/version/SHA-256 快照；确认后逐文件执行并写 ChangeSet。任何响应不得返回三个目录的宿主机绝对路径。

### 19.1 主分类目录只读接口

```text
GET /api/classification/organization/tree
GET /api/classification/organization/files?category_id={stable_id}&scope=descendants&page=1&page_size=20
```

以上两个认证接口会额外签发不含用户身份的 `public_access_token`，供 MCP 生成 WorkBuddy 浏览器深链接。
带签名令牌的公开只读等价接口为：

```text
GET /api/classification/organization/public/tree?access_token={signed_capability}
GET /api/classification/organization/public/files?access_token={signed_capability}&category_id={stable_id}&scope=descendants&page=1&page_size=20
```

公开令牌 audience 固定为 `file-agent-public-classification-access-v1`，scope 固定为
`organization-classification-read`，不包含登录用户 ID、角色、文件路径或正文。它按 WorkBuddy 链接需长期
可打开的产品要求不设置到期时间；更换部署 `JWT_SECRET_KEY` 会使既有链接失效。公开接口只返回与认证接口
相同的分类树、安全文件投影和独立预览/下载能力链接，不提供任何分类、移动、改名或其他写操作。

`tree` 按当前 taxonomy 返回父子节点、直接文件数和包含后代的去重文件数，并在树首部增加
`category_id=__needs_review__` 的虚拟“待复核”节点。计数和清单只包含共享工作区的 `ACTIVE`
工作副本；活动主分类只认当前版本的 `PRIMARY + AUTO_APPLIED/CONFIRMED` 关系。建议分类、
已拒绝关系、`ORGANIZING` 文件和 Shadow 组织决策不得参与计数。

图片年份目录不会动态写回 taxonomy。`tree` 在“学院”节点下根据活动主分类关系投影
`category_id=__image_upload_date__:{YYYY}` 的虚拟年份节点；`files` 接受该后端签发 ID，
只返回对应年份的上传图片。年份节点属于组织视图，不表示系统从图片正文识别了具体学院。
既有 `YYYY-MM-DD` 节点及受管源图片修改日期兜底继续兼容读取。

`files` 支持 `scope=direct|descendants` 和服务端分页。传入 `__needs_review__` 等价于读取当前版本
最新的非 Shadow `NEEDS_REVIEW` 组织决策。响应只包含稳定业务 ID、逻辑相对路径、分类状态、
复核原因码和时间等安全字段，不返回绝对路径、策略阈值、正文或模型内部输入。接口为只读；移动、
改名、删除等操作仍必须创建并确认 OperationPlan。

## 20. Adaptive Planner Admin APIs

## Classification v10 supersession

本节优先于本文件中较早的“分类待复核”“`__needs_review__` 虚拟节点”及“SET_PRIMARY/MOVE 必须确认”的历史描述。

分类输出只对新流程公开 `CLASSIFIED` 或 `OTHER`，不创建新的分类 `NEEDS_REVIEW` 状态、分类待办或虚拟树节点。正文不足以形成具体业务类、但能可靠确定学校/学院和部门时，可把 PRIMARY 设置为该部门不可召回的 `.issued/.other` 范围 fallback；有可定位正式文号进入 `.issued`，否则进入 `.other`。文件名严格文号中的机关前缀若唯一映射到受控部门，也可作为窄范围元数据例外进入该部门 `.issued`；它不得生成具体业务叶类。组织范围或部门也无法可靠确定时才返回 `system.other` 与 `OTHER`。

`GET /api/classification/organization/tree` 返回 `schema_version=2`、业务及范围 fallback 节点计数和全局 `other` 节点；不得再返回 `__needs_review__`。`GET /api/classification/organization/files` 接受公开树中可落位的范围 fallback 或 `system.other`，不接受 `__needs_review__`。树与列表响应都应同时区分 `effective_primary`、`pending_placement`、`classification_outcome`、`legacy_location` 和与分类无关的 `pending_decision`，避免把重复、风险、重命名或冲突处理误显示为分类复核。

下列直接请求是单次明确授权，不调用 `/confirm`，也不插入伪造的 `OperationConfirmation`：

```text
POST /api/classification/working-copies/{working_copy_id}/primary-category
POST /api/classification/working-copies/{working_copy_id}/placement
POST /api/integrations/v1/working-copies/{working_copy_id}/primary-category
POST /api/integrations/v1/working-copies/{working_copy_id}/placement
```

请求必须包含稳定对象、当前版本和 revision，以及目标 category 或受控目录。后端完成身份、授权范围、taxonomy、冲突和版本校验后，创建 `authorization_mode=EXPLICIT_REQUEST` 的内部 OperationPlan、placement operation、ToolInvocation、ChangeSet 和路径审计，并返回真实异步状态。对象或目标有歧义时先返回选择；选择完成后执行同一请求，不追加确认。删除、覆盖、独立重命名、恢复和外发不在此例外内。

批量和查询响应中的 `ingest_final_filename` 是导入完成时锁定的审计快照，之后文件重命名不会改变它；`current_filename` 必须依据当前 `final_working_copy_id` 投影。当前工作副本删除、失效或不存在时，响应还必须明确相应的当前状态，而不能把旧快照误称为当前名称。

### 20.1 List Capability Suggestions

```text
GET /api/admin/capability-suggestions?status=NEW&limit=100
```

只允许 ops/admin。响应是脱敏、去重后的能力缺口，不包含用户消息全文、文件正文、Prompt 或 Tool 输入。

### 20.2 Review Capability Suggestion

```text
POST /api/admin/capability-suggestions/{suggestion_id}/review
```

Request:

```json
{
  "status": "UNDER_REVIEW",
  "review_note": "评估是否进入下一版本"
}
```

ops 可以标记评审中、拒绝或合并；只有 admin 可以标记接受或已实现。任何状态变化都不会自动创建代码、
注册 Tool、启用 Skill 或扩大权限。

### 20.3 Read Planner Shadow Metrics

```text
GET /api/admin/planner-shadow/metrics?limit=5000
```

响应包含当前聚合批次的 `catalog_fingerprint`、`schema_version`、样本数、schema 校验通过率、
决策/范围/风险/确认一致率以及错误码计数。服务默认只聚合最新 Catalog 与 Planner schema 的同一批
样本，失败生成和失败校验同样计入分母。接口不能修改 `ADAPTIVE_PLANNER_MODE` 或灰度比例，也不能
返回 Shadow 决策中的输入内容。

## 21. WorkBuddy/MCP 批量导入 API

独立新增的共享累计表格 Demo 使用 `/api/structured-datasets`，不修改本节旧导入/OCR 契约。
所有登录用户共用数据集及 ACTIVE 工作副本，无新增 owner 授权；受独立
`WORKBUDDY_STRUCTURED_DATASET_DEMO_ENABLED` 开关控制。完整 API 请求、查询与导出行为见
[Demo 契约](2026-09-18-workbuddy-structured-dataset-demo.md#api-契约)。

2026-09-20 起，累计 Excel 增加以下目标解析接口：

```text
POST /api/structured-datasets/from-excel
GET  /api/structured-datasets/targets/by-filename?filename=<完整文件名.xlsx>
```

`from-excel` 接受已发布的当前 `.xlsx` 或 `.xls` 工作副本 Document/Version ID。`.xlsx` 同步读取真实非空工作表、标题和已有行；
`.xls` 必须同时提交属于同一当前版本的已完成 WorkBuddy `extraction_run_id` 和
`legacy_target_policy=CONVERT_TO_XLSX`。服务端返回 HTTP 202、`PREPARING_TARGET` 和
`filesystem_job_id`，由 `STRUCTURED_EXTRACTION` worker 复用受控 LibreOffice 派生件链路异步提升为 `.xlsx`。
任务完成后以原幂等键重试可取得最终 `dataset_id + working_copy_id + document_id + document_version_id` 绑定。
格式提升保留同一 Document/WorkingCopy，源 `.xls` 作为隐藏历史版本，普通文件列表只显示最终 `.xlsx`。
未指定工作表且存在多个
非空工作表时返回 `TARGET_EXCEL_SHEET_AMBIGUOUS`。按文件名解析使用当前共享工作区活动文件的完整文件名精确
匹配；零个或多个命中分别返回 `TARGET_EXCEL_NOT_FOUND`、`TARGET_EXCEL_AMBIGUOUS`，不得自动选择。

`POST /api/structured-datasets` 可额外接收最终 `filename`；省略时以 `name` 生成可读 `.xlsx` 名称。
数据集详情和解析结果返回实际 `filename`、`sheet_name`、稳定工作副本/文档/版本 ID。已经发布为工作副本的
目标再次 `records` 追加时，必须同时提交 `target_working_copy_id`、`target_document_id` 和
`target_document_version_id`；缺失或确认期间版本变化分别返回 `TARGET_EXCEL_BINDING_REQUIRED`、
`TARGET_EXCEL_VERSION_CONFLICT`。当前真实 Excel 标题与冻结 schema 不一致时返回
`TARGET_EXCEL_SCHEMA_CONFLICT`。

当前可见文件物理 basename、文件列表名称和下载名称必须完全一致；历史内容只在同一 Document 的
DocumentVersion 与内部 `.versions` 路径中保留。受控重命名同步 `WorkingCopy.filename` 和数据集目标文件名，
不移动或覆盖内部历史版本。详细规则见
[Excel 目标表与按文件名持续追加规范](2026-09-20-workbuddy-excel-target-continuation-spec.md)。

该接口面默认由 `INTEGRATION_INGEST_ENABLED=false` 关闭；试点部署显式设为 `true` 后才接受请求。
关闭时所有 `/api/integrations/v1` 路由统一返回 `503 / INTEGRATION_INGEST_DISABLED`，不能只依赖
WorkBuddy 是否展示工具来控制外部导入权限。

MCP外部工具除导入外还封装`file_search`、`file_read`、`evidence_answer`、
`file_search_clarification_resolve`、`file_rename`、`operation_plan_get`和`operation_plan_confirm`。
这些工具不新增第二套业务API：搜索固定调用只读`POST /api/search`；读取和证据回答复用聊天主入口及
证据回答兼容入口；明确重命名复用现有Agent与OperationPlan审计链路。文件范围必须使用后端返回的稳定
Document ID，不接受路径或正文；读取只允许固定只读模式，证据问答不接受客户端提供Evidence，操作确认
不能修改计划中的对象或before/after。

`file_search` 会把搜索 API 的相对公开链接按 `FILE_AGENT_API_BASE_URL` 转换为浏览器可达的绝对地址，
并以“文件名 / 依据 / 操作”三列表格输出；操作列直接包含“预览”和“下载”链接。文件类型、逻辑路径、
分类路径、相关度和稳定 ID 不进入用户展示。尚未生成工作副本的结果显示“工作副本生成中”。既有
`file_download` 工具继续保留，供宿主需要 MCP 本机资源引用时兼容使用。

新通道先固定目录导入清单，再按条目流式接收文件字节。清单登记和 seal 都不表示文件已经上传、解析、
分类或归档成功；只有内容端点返回的逐项状态和后续任务状态可以证明该条目已开始处理：

```text
POST /api/integrations/v1/ingest-batches
POST /api/integrations/v1/ingest-batches/{batch_id}/items
POST /api/integrations/v1/ingest-batches/{batch_id}/seal
POST /api/integrations/v1/ingest-batches/{batch_id}/resume
GET  /api/integrations/v1/ingest-batches/{batch_id}
GET  /api/integrations/v1/ingest-batches/{batch_id}/items?cursor=...&limit=100
PUT  /api/integrations/v1/ingest-batches/{batch_id}/items/{item_id}/content
GET  /api/integrations/v1/ingest-items/{item_id}/duplicate-review
GET  /api/integrations/v1/ingest-items/{item_id}/duplicate-comparison
GET  /api/integrations/v1/ingest-items/{item_id}/duplicate-comparison/content
GET  /api/integrations/v1/ingest-items/{item_id}/duplicate-comparison/preview
POST /api/integrations/v1/ingest-items/{item_id}/duplicate-decision
POST /api/integrations/v1/ingest-items/{item_id}/retry
POST /api/integrations/v1/ingest-items/{item_id}/cancel
POST /api/integrations/v1/extraction-tasks/{task_id}/claim
POST /api/integrations/v1/extraction-tasks/{task_id}/renew
GET  /api/integrations/v1/extraction-tasks/{task_id}/pages/{page_number}
POST /api/integrations/v1/extraction-tasks/{task_id}/results
GET  /api/integrations/v1/document-extraction-tasks/{task_id}
POST /api/integrations/v1/document-extraction-tasks/{task_id}/claim
POST /api/integrations/v1/document-extraction-tasks/{task_id}/resume
POST /api/integrations/v1/document-extraction-tasks/{task_id}/renew
GET  /api/integrations/v1/document-extraction-tasks/{task_id}/source
POST /api/integrations/v1/document-extraction-tasks/{task_id}/confirmation-previews
POST /api/integrations/v1/document-extraction-tasks/{task_id}/confirmation-previews/{confirmation_id}/confirm
POST /api/integrations/v1/document-extraction-tasks/{task_id}/results
```

2026-09-13 的公开对比例外：仅 `duplicate-comparison`、`duplicate-comparison/content`、
`duplicate-comparison/preview` 这三个 GET 接口无需 JWT。任何网络可达者只要持有有效的条目、review、
候选 ID 与修订参数，均可读取固定候选的两侧内容；服务端仍检查 review 等待状态、期限、候选归属、
版本/快照和文件实际状态。链接失效后不能继续读取。`duplicate-review`、`duplicate-decision`、批次管理、
普通文件下载和其他接口仍需 JWT，公开对比不授予任何文件写入或决定权限。

创建批次请求示例：

```json
{
  "client_id": "workbuddy-local",
  "request_id": "request-20260908-001",
  "idempotency_key": "batch-submit-event-001",
  "source_root_ref": "local-materials",
  "relative_directory": "待导入",
  "recursive": true,
  "ingest_policy": "AUTO_ORGANIZE",
  "placement_mode": "BY_CATEGORY",
  "rule_profile": "content_based",
  "extraction_profile": "DEFAULT",
  "extraction_save_policy": "DIRECT_ARCHIVE",
  "user_request": null,
  "conversation_id": null
}
```

`source_root_ref` 是 MCP 本地配置中的逻辑引用，`relative_directory` 是该根内的 POSIX 相对目录；API
不得接收本地绝对路径。`user_request=null` 只表示没有额外总结或读取请求，seal 后的文件仍默认进入
分类、命名、按主分类落位和索引流水线。同一 `user_id + client_id + idempotency_key` 的完全相同请求
返回原批次；载荷不同返回 `IDEMPOTENCY_CONFLICT`。

`extraction_save_policy` 默认 `DIRECT_ARCHIVE`，保持纯归档内部解析/OCR直接提交。用户明确要求提取正文、
字段或表格时，受控 WorkBuddy 入口必须提交 `extraction_profile=WORKBUDDY_DOCUMENT` 和非空原始任务文字。
普通显式提取默认 `CONFIRM_BEFORE_SAVE`；盖章项目专用 Skill 默认 `DIRECT_ARCHIVE` 直接保存，
其他任务只有用户明确授权直接保存时才可使用该策略。确认模式先通过
`confirmation-previews` 登记本机计算的完整结果 SHA-256；预览请求只接受来源、Provider、覆盖状态和计数，
未知的 `units/text/blocks` 字段会被拒绝。用户看到结果并在后续消息明确确认后调用 confirm；最终 results
必须与确认指纹完全一致，否则分别返回 `EXTRACTION_CONFIRMATION_REQUIRED` 或
`EXTRACTION_RESULT_CHANGED_AFTER_CONFIRMATION`，且不得创建正文页面或结构化记录。

WorkBuddy 图片必须由宿主侧的可用 OCR 能力识别，但不绑定具体 Skill、工具或 Provider。
`client_id=workbuddy-attachment` 或 `workbuddy-local` 的旧分页 OCR `results`，以及
`WORKBUDDY_DOCUMENT` 图片的预览和最终 `results`，都必须用非空 `provider_name` 记录实际调用的
OCR Provider 或工具标识；后端不对名称设置固定白名单。WorkBuddy 图片无法创建外部 OCR 任务时
关闭式失败，不得继续归档后调用 File Agent 内部 OCR。该限制不改变普通网页/API 非 WorkBuddy 图片的
OCR Provider 配置。

`WORKBUDDY_DOCUMENT` 的 `.xls` 与 `.xlsx` 来源统一返回 `source_kind=SPREADSHEET`，不进入图片 OCR。
提交结果中的每个工作表必须使用 `kind=SHEET`、真实 `sheet_name` 且不带 `page_number`；工作表内
`TABLE_CELL` block 必须包含真实 `row_index` 与 `column_index`。同一结果中工作表名重复、缺少表名或混入
其他 unit kind 时返回 422，不能发布正文。MCP `document_extraction_claim` 必须把租约、版本、哈希、保存策略
和已校验资源作为结构化结果返回；`document_extraction_preview.preview_result` 是确认前向用户展示的唯一结果来源。

文档提取的完整任务状态为 `COMPLETE`（底层 `DocumentExtractionRun` 仍为 `COMPLETED`）。完整结果
提交后再次 claim 返回 `EXTRACTION_ALREADY_COMPLETED`；同一提交键和载荷重放返回 `ok=true`。
`POST .../{task_id}/resume` 及 MCP `document_extraction_resume` 仅接受已有固定提交键/指纹、完整运行、
已保存页面且源版本 SHA-256 一致的任务；若原导入条目仍在等待外部提取，则幂等推进原归档链，
否则只规范化误领状态。不重新读取/OCR、不重存正文，也不能用此接口跳过用户确认。

追加清单请求按页提交，单次最多 200 项：

```json
{
  "items": [
    {
      "client_item_id": "item-001",
      "source_root_ref": "local-materials",
      "source_relative_path": "待导入/材料一.pdf",
      "original_filename": "材料一.pdf",
      "size_bytes": 1024,
      "mtime_ns": 1788850000000000000,
      "expected_sha256": null
    }
  ]
}
```

后端校验逻辑根、目录范围、文件名与路径末段、大小、时间和可选 SHA-256。相同
`batch_id + client_item_id` 仅在完整来源快照一致时视为幂等重试；任何字段变化都返回
`IDEMPOTENCY_CONFLICT`。`seal` 至少要求一个条目；seal 后追加返回 `MANIFEST_SEALED`，重复 seal
返回同一修订。

批次响应包含 `manifest_status`、`manifest_revision`、`result_revision`、冻结策略、逐状态 `counts`、
`display_status`、`final_receipt_ready` 和结构化 `receipt`。仍有自动任务或OCR时`display_status=PROCESSING`；
只剩终态或重复待确认时为`FILE_PROCESSING_COMPLETED`，即使后台聚合状态因混合结果仍是`PARTIAL`。
条目分页除通用 `stage/status` 外，明确返回 `ingest_status`、`extraction_status`、
`organization_status`、`index_status` 和 `user_task_status`，以及逻辑来源路径和最终对象 ID；不返回
宿主机路径、文件正文、内部归档记录 ID 或任务载荷。批次 `receipt` 同时返回 `new_file_count`、
`reused_count`、`excluded_count` 和按最终 Document ID 去重的 `retained_file_count`。无权访问的批次
与不存在批次统一返回 `INGEST_BATCH_NOT_FOUND`，防止跨用户枚举。

`batch_get` 所消费的条目分页对 `SUCCEEDED/PARTIAL` 且已发布的文件额外返回
`primary_category={category_id, category_path, status}` 和 `classification_outcome=CLASSIFIED|OTHER`。
主分类只读取最终工作副本当前版本的 `PRIMARY + AUTO_APPLIED/CONFIRMED` 关系；没有生效关系的历史文件
不得伪造 `system.other`，此时 `primary_category=null` 且结果状态按公开分类目录语义返回 `OTHER`。
未发布、失败、取消或仍在处理的条目两个字段均为 `null`。该批次投影不返回分类证据或关键词，也不触发
重新分类；需要依据时继续使用独立只读检索或证据能力。

成功发布的条目必须区分导入历史快照和当前工作副本投影：`ingest_final_filename` 固定为导入完成时
的名称，兼容旧记录时读取 `result.ingest_final_filename`，缺失则回退到历史
`result.final_filename`；`result.final_filename` 继续作为旧客户端可读的导入快照，不得在后续改名时
覆盖。`current_filename`、`current_file_status`、`current_file_available`、
`current_working_copy_revision` 和 `current_document_version_id` 每次根据 `final_working_copy_id` 从当前
工作副本批量投影。活动文件返回 `ACTIVE/true`；回收站文件返回 `TRASHED/false` 并保留最后名称；
尚未发布返回 `NOT_PUBLISHED`；成功条目的工作副本关联不存在或失效时返回 `UNAVAILABLE`。后续文件
生命周期变化不递增导入批次的 `result_revision`，调用方应使用 `current_working_copy_revision` 判断
当前投影是否变化。

内容端点使用字段名为 `file` 的 multipart 文件流，仅接受 `SEALED` 批次。后端沿用旧上传入口的扩展名、
MIME、大小、隔离区、DocumentVersion 和原件保护规则，并额外校验 multipart 文件名、实际大小及可选
SHA-256 与固定清单一致。来源快照变化返回 `SOURCE_SNAPSHOT_CHANGED`，删除本次未提交的暂存字节和
Document，只在对应条目保留失败回执。接收成功后在同一事务中绑定上传版本、归档记录及
`CHECK_UPLOAD_DUPLICATES` 任务，条目进入 `RUNNING/EXACT_CHECK`；不再要求调用方补发聊天文字。

相同条目内容端点的网络重试返回原 `filesystem_job_id`，不得重复创建 Document、版本或任务。响应中的
`item.id` 是外部可恢复的 `upload_id`；内部上传版本和归档记录 ID 不对 MCP 暴露。任务进度继续通过当前
用户权限范围内的 `GET /api/jobs/{job_id}` 查询。

`resume` 只返回原清单中仍为 `PENDING/RECEIVE` 且没有上传版本的条目 ID，不重置 `FAILED`、
`CANCELLED`、等待重复确认或任何已完成结果。MCP 必须同时读取本机不可变来源快照和后端条目状态；大小或
修改时间发生变化时停止恢复，并要求创建新批次。

重复确认响应固定返回 `review_id`、`review_revision`、`comparison_phase`、候选 `candidate_id` 和
`allowed_decisions`。同批重复还必须返回 `duplicate_group_id`、`group_revision` 和完整的
`group_member_item_ids`；决定请求除独立的 `client_id/request_id/idempotency_key` 外，必须原样带回
`review_id/review_revision/group_revision/group_member_item_ids/candidate_id/decision`。候选修订变化返回
`DUPLICATE_REVIEW_REVISION_CONFLICT`，重复组成员变化返回 `DUPLICATE_GROUP_REVISION_CONFLICT`，客户端
刷新真实 review 后才能重新选择，不能根据文件名猜测目标。同批完整哈希重复项只启动一个主查重任务，
后到成员可选择 `WAIT_AND_REUSE`；主任务成功后绑定相同最终文件 ID，失败或取消时只报告依赖失败，不自动
另存，也不执行其后续任务。现有文件候选继续支持 `USE_EXISTING_FILE`，只替换本次引用，不自动修改已有
名称或人工分类。

`rule_profile=content_based` 不向分类或命名器提供来源目录信号；只有用户显式选择
`legacy_school_materials` 时，后端才把固定清单中的 `source_root_ref + source_relative_path` 作为
只读规则上下文，用于既有职称/应聘材料包规则。该上下文不能成为服务器写入路径，也不能替代正文证据。

批次状态按逐项事实聚合：仍有自动处理项时为 `RUNNING`；只剩成功、失败、取消、过期或重复待确认时生成
终态，其中混合结果为 `PARTIAL`。成功项加用户主动取消项仍为 `SUCCEEDED`；全部取消为 `CANCELLED`，全部
过期为 `EXPIRED`，全部失败为 `FAILED`。因此“3 成功 + 1 待确认 + 1 失败”返回 `PARTIAL`，展示层应显示
“文件处理完成”并保留重复确认入口。

`retry`与`cancel`请求必须携带`client_id/request_id/idempotency_key`及可选`reason`。接收失败时，
重试重新开放原固定清单项；阶段任务失败时只重置原幂等任务。文件已经成功发布而附带总结/读取失败时，
重试只重开固定文件集合的附带请求，不重新分类、命名或归档。取消只作用于尚未发布条目；如果文件已经
发布，只能取消尚未被 worker 领取的附带请求并保留条目成功状态，不能删除或回滚真实导入结果。
两者同键不同载荷均返回`IDEMPOTENCY_CONFLICT`。

外部OCR领取返回随机租约token和固定页资源，数据库只保存token哈希。页面下载必须同时提交worker和
租约token；结果提交校验用户、租约、源版本、SHA-256和完整任务页集合。相同`submission_key`与相同结果
返回原结果，不同结果返回冲突。允许部分提取时任务返回`PARTIAL`、保存失败页和覆盖率并继续保守整理，
不能把失败页伪装为完整正文，也不会隐式调用旧内部OCR。

## 2026-09-22：统一 Excel 任务（0.1.32）

新增 POST /api/structured-datasets/tasks/preview、GET /tasks/{task_id}、POST /tasks/{task_id}/confirm、
POST /tasks/{task_id}/commit（后三项同前缀）。任务按当前用户隔离；写入仍经 LangGraph 白名单和 ChangeSet。
preview 接收 request_key、result_digest、review_mode、manifest；拒绝候选正文。confirm 只接指纹；
commit 首次接指纹与严格 TaskPayload，之后只接指纹恢复。MCP 的 preview 在本地缓存候选，confirm 自动调用 commit，
依赖未完成返回未发布状态。HTTP 200 只代表阶段成功，不能替代 status=COMPLETED/excel_published=true。
返回文件名、稳定对象与版本、本轮记录/单元格/勾数量；真正完成须核验当前工作副本及版本文件。
具体 schema 与状态见修复方案和插件 references/task-payload.md。旧细粒度接口保持兼容。

可选字段 fragments（精确原文拼接）、blank_reason、approval（含 WHOLE_SECTION 无编号整栏）、
assessment（完整标题、ALL/ANY/AT_LEAST、minimum/required_groups、白名单比较、未确定原因）同时用于 API/MCP。
query 返回原事实与 display_value，export 只用展示值加一次末尾勾；不改正文/表头。
旧字段缺省不改变行为；缺失评分的已授权统一任务须经原文证据/类型验证，不冒充 OCR 高分。

### 0.1.33 复杂模板错误与任务终态

旧 `.xls` 的复杂 `layout` 若固定 WorkBuddy 提取运行没有表头范围内真实 `TABLE_CELL` 坐标，
`from-excel` 在创建转换 job 前返回 HTTP 422、`TARGET_EXCEL_HEADER_CELLS_MISSING`。
统一任务的 `commit` 对该确定性模板错误返回 `status=NEEDS_INPUT`、`error.code` 和
`next_action=create_new_preview`，不创建数据集或 Excel。worker 最终转换失败会同步父任务：
校验类错误为 `NEEDS_INPUT`，其他终态为 `FAILED`；`task_get` 同时返回 `filesystem_job_id`。
对于更新前已悬挂的任务，`task_get` 会根据固定失败 job 呈现失败终态。
`FAILED`/`NEEDS_INPUT` 不应再对同一 task_id 反复 commit，需修正来源或模板并重新预览。
上传 `.xlsx` 若提供 WorkBuddy `extraction_run_id`，服务端也将其真实网格与当前文件逐格核对。

### 0.1.34 盖章项目专用模板的 B–I 身份列

仅 `file-agent-sealed-item-extraction` 专用流程可在统一表格任务 `manifest` 中显式传
`identity_column_range="B:I"`，并须同时设置 `sealed_only=true`、绑定实际覆盖物理 B–I 列的
已上传或既有 Excel 模板。该标记不由普通表格任务自动设置；省略时原有“所有非空业务列须有
`approval`”的行为保持不变。B–I 身份格仍须逐格提供可验证的 `evidence_refs` 或 `fragments`，
但不要求盖章 `approval`，不接受 `assessment`，导出不加 `√`。B–I 外的业务列仍按盖章和资格规则校验，
预览确认、目标版本和发布规则不变。

## 2026-09-23：并行的 WorkBuddy 完整 Excel 回传

独立开关 `WORKBUDDY_EXCEL_WRITEBACK_ENABLED=true` 且既有结构化数据集开关开启时，
新增 `POST /api/excel-writeback/checkout`、`GET /api/excel-writeback/tasks/{task_id}`、
`POST /api/excel-writeback/tasks/{task_id}/preview`、`POST /api/excel-writeback/tasks/{task_id}/confirm`、
`POST /api/excel-writeback/tasks/{task_id}/publish`。旧 `/api/structured-datasets` 完全保留。
checkout 按完整文件名唯一解析已注册 XLSX，固定数据集、工作副本、DocumentVersion、SHA-256、
revision、工作表、完整字段和布局；同键异目标/版本冲突。preview 只接候选与文件共同摘要以及文件 SHA-256，
确认模式必须用同一摘要 confirm。publish 是 multipart：`result_digest`、`file_sha256`、
`payload_json`（严格 `TaskPayload`）和同名 `.xlsx` 文件，最大 32 MiB。服务端核对来源证据、
当前版本 CAS、逐格展示值与未授权 OOXML 改动，才新增同一 Document 的版本并更新当前工作副本；
失败不返回 `excel_published=true`。MCP `excel_writeback_apply` 在 WorkBuddy 本机按冻结基线写入，
不把候选表格交给旧服务端导出器重新生成。完整设计和边界见
`docs/2026-09-23-workbuddy-excel-writeback-proposal.md`。
## Excel 回传发布状态（2026-09-24）

`POST /api/excel-writeback/tasks/{task_id}/publish` 与旧 `POST /api/structured-datasets/{dataset_id}/exports` 可能返回 `status=PUBLISHING`、`excel_published=false`、`saved_to_server=false`；这代表数据库已登记不可变候选，但同名可见工作副本还未通过哈希核验，客户端不得告知用户“已完成”。任务轮询在真正完成后才返回 `COMPLETED`。当前工作副本下载、目标解析/查询及变更计划在发布未完成时返回 HTTP 423；`GET /api/working-copies` 的 `publication_status` 可为 `DB_COMMITTED` 或 `NEEDS_REPAIR`。历史不可变导出不因新版本待同步而删除。回传请求体超过 36 MiB 或 XLSX 安全阈值时返回 HTTP 413；损坏/危险 OOXML 返回 422。

已发布数据行更正使用独立路由：`POST /api/excel-writeback/corrections/checkout`、`GET /api/excel-writeback/corrections/tasks/{task_id}`、`POST /api/excel-writeback/corrections/tasks/{task_id}/preview`、`POST /api/excel-writeback/corrections/tasks/{task_id}/confirm`、`POST /api/excel-writeback/corrections/tasks/{task_id}/publish`。checkout 必须指定服务器当前完整文件名、稳定 `record_id`、实际 `row_number` 和幂等键；返回冻结工作副本版本、来源提取运行及该行旧值。更正候选逐格指定 `field_key/before/after/field`，只可引用同一已归档来源版本，必须经确认后发布；旧的新增行回传端点仍禁止改写既有非空格。成功后同一记录产生数据集新 revision 和工作副本新 DocumentVersion，不新增人员行。候选版本变化、旧值不符、额外改单元格或缺少审批证据均拒绝。

手工补全整份 Excel 使用 `POST /api/excel-writeback/manual-revisions/publish`。multipart 包含 `filename`、`request_key`、`base_document_version_id`、`base_sha256`、`base_revision`、`file_sha256` 和同名 `.xlsx` 文件；请求体仍受 36 MiB、文件受 32 MiB 上限。服务端唯一解析已发布同名目标，核对冻结基线、XLSX 安全结构和现有人员行，拒绝清空旧非空格、新增人员、表头/工作表/合并结构或公式变化。成功后只为同一 WorkingCopy 发布新 DocumentVersion；原来源成员和旧版本不变。WorkBuddy 先用 `excel_manual_revision_checkout` 取得编辑前基线，再以本轮可信附件调用 `excel_manual_revision_publish`。详见 `docs/2026-09-29-workbuddy-manual-excel-revision.md`。
