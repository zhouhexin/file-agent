// AgentRun 回执组件展示结构化执行结果，文件打开仍交由上层受控回调处理。
import { useEffect, useState, type ReactNode } from 'react';
import { AlertCircle, CheckCircle2, FileText, Folder } from 'lucide-react';

import { getOperationPlan } from '../../api/client';
import type {
  ManagedFileResult,
  OperationPlanResponse,
  SendMessageResponse,
  TaskResult,
} from '../../types';
import { DocumentResultCard } from './DocumentResultCard';
import { OperationPlanCard } from './OperationPlanCard';
import { RenameSuggestionReceipt } from './RenameSuggestionReceipt';
import { SearchResultsReceipt } from './SearchResultsReceipt';
import { TrashRestoreSelectionCard } from './TrashRestoreSelectionCard';
import { FileSearchClarificationCard } from './FileSearchClarificationCard';
import { EvidenceAnswerReceipt, FileSelectionReceipt } from './EvidenceAnswerReceipt';
import { ClassificationClarificationCard } from './ClassificationClarificationCard';
import { ClassificationTreeReceipt } from './ClassificationTreeReceipt';
import { FilenameConflictCard } from './FilenameConflictCard';
import { FileTaskReceiptShell } from './FileTaskReceiptShell';
import { StructuredExtractionReceipt } from './StructuredExtractionReceipt';
import { FieldTableReceipt } from './FieldTableReceipt';
import type { ChatAttachment } from './presentation';
import { findAttachmentByDocumentId, formatFileSize } from './presentation';

const CHANGESET_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

type AgentRunReceiptProps = {
  token?: string;
  state?: 'running' | 'failed';
  taskResult?: TaskResult;
  attachments?: ChatAttachment[];
  onOpenAttachment?: (file: ChatAttachment) => void;
  onOpenDocument?: (documentId: string, filename: string) => void;
  onOpenManagedFile?: (file: ManagedFileResult) => void;
  onFollowupResult?: (response: SendMessageResponse) => void;
  onOperationConfirmed?: () => Promise<void>;
  onUsePrompt?: (prompt: string) => void;
};

export function AgentRunReceipt({
  token,
  state,
  taskResult,
  attachments = [],
  onOpenAttachment,
  onOpenDocument,
  onOpenManagedFile,
  onFollowupResult,
  onOperationConfirmed,
  onUsePrompt,
}: AgentRunReceiptProps) {
  const [operationPlan, setOperationPlan] = useState<OperationPlanResponse | null>(null);
  const results = taskResult?.document_results ?? [];
  const attachmentDocumentIds = new Set(
    attachments.map((attachment) => attachment.document_id).filter(Boolean),
  );
  const visibleClassificationResults = (
    taskResult?.display_mode === 'classification_cards'
    && attachmentDocumentIds.size > 0
  )
    ? results.filter((result) => attachmentDocumentIds.has(result.document_id))
    : results;

  useEffect(() => {
    let cancelled = false;
    const planId = taskResult?.operation_plan_id ?? '';
    if (!token || !isPersistedOperationPlanId(planId)) {
      setOperationPlan(null);
      return;
    }
    getOperationPlan(token, planId)
      .then((plan) => {
        if (!cancelled) setOperationPlan(plan);
      })
      .catch(() => {
        if (!cancelled) setOperationPlan(null);
      });
    return () => {
      cancelled = true;
    };
  }, [taskResult?.operation_plan_id, token]);

  if (state === 'running') {
    // 不暴露内部 Agent、Skill 和 Tool 状态，但不能把正在处理的轮次渲染成空白。
    return (
      <section className="agent-run-receipt" aria-live="polite">
        <div className="agent-run-summary">
          <strong>正在处理你的请求…</strong>
        </div>
      </section>
    );
  }

  if (state === 'failed') {
    return (
      <section className="agent-run-receipt">
        <div className="agent-run-summary agent-run-summary--failed">
          <strong>处理失败</strong>
          <span>请稍后重新发送。</span>
        </div>
      </section>
    );
  }

  if (!taskResult) {
    return null;
  }

  const presentation = taskResult.presentation;
  const wrapFileTask = (content?: ReactNode) => (
    presentation ? (
      <FileTaskReceiptShell presentation={presentation} onUsePrompt={onUsePrompt}>
        {content}
      </FileTaskReceiptShell>
    ) : content
  );

  // 历史恢复和实时接口都可能直接携带失败状态。不能只依赖 ChatTurn 的本地状态，
  // 否则后端已失败的任务会被渲染成没有任何内容的空白区域。
  if (taskResult.task_status === 'failed') {
    if (presentation) {
      return wrapFileTask(
        taskResult.final_response ? (
          <p className="agent-chat-response">{taskResult.final_response}</p>
        ) : undefined,
      );
    }
    return (
      <section className="agent-run-receipt">
        <div className="agent-run-summary agent-run-summary--failed">
          <strong>本次请求未能完成</strong>
          <span>{taskResult.final_response || '请稍后重试；如问题持续出现，请查看服务端日志。'}</span>
        </div>
      </section>
    );
  }

  if (
    taskResult.task_status === 'processing'
    && !taskResult.final_response
    && taskResult.document_results.length === 0
    && !taskResult.managed_file_result
    && !taskResult.file_search_result
    && !taskResult.evidence_answer_result
    && !taskResult.structured_extraction_result
    && !taskResult.field_table_result
    && !taskResult.file_selection_result
  ) {
    // 异步任务刚入队时尚无最终回执；只展示通用处理状态，不暴露导入、索引或队列细节。
    if (presentation) {
      return wrapFileTask();
    }
    return (
      <section className="agent-run-receipt" aria-live="polite">
        <div className="agent-run-summary">
          <strong>正在处理，完成后会自动更新这里。</strong>
        </div>
      </section>
    );
  }

  const managedFileResult = taskResult.managed_file_result;
  const renamePlanResult = taskResult.rename_plan_result;
  const pendingDecisions = taskResult.pending_decisions ?? [];
  const classificationCards = (
    taskResult.display_mode === 'classification_cards'
    && visibleClassificationResults.length > 0
  ) ? (
    <ClassificationTreeReceipt
      results={visibleClassificationResults}
      attachments={attachments}
      token={token}
      agentRunId={taskResult.task_id}
      onOpenDocument={onOpenDocument}
      onOpenAttachment={onOpenAttachment}
    />
  ) : null;

  if (taskResult.response_type === 'rename_plan') {
    const hasVisibleRenameSuggestions = Boolean(
      renamePlanResult?.suggestions?.some(
        (item) => !item.proposed_filename || item.status !== 'READY',
      ),
    );
    return (
      <>
        {operationPlan && token ? (
          <OperationPlanCard
            plan={operationPlan}
            token={token}
            onConfirmed={async () => {
              setOperationPlan(await getOperationPlan(token, operationPlan.id));
              await onOperationConfirmed?.();
            }}
          />
        ) : null}
        {renamePlanResult && hasVisibleRenameSuggestions ? (
          <RenameSuggestionReceipt token={token} result={renamePlanResult} onOpenManagedFile={onOpenManagedFile} />
        ) : taskResult.final_response ? (
          <p className="agent-chat-response">{taskResult.final_response}</p>
        ) : null}
        {classificationCards}
      </>
    );
  }

  if (
    taskResult.response_type === 'filename_conflict'
    && taskResult.filename_conflict_result
  ) {
    return <FilenameConflictCard result={taskResult.filename_conflict_result} />;
  }
  if (
    taskResult.response_type === 'classification_clarification'
    && taskResult.classification_clarification_result
    && token
  ) {
    return (
      <ClassificationClarificationCard
        result={taskResult.classification_clarification_result}
        token={token}
      />
    );
  }
  if (
    taskResult.response_type === 'classification_decision'
    && taskResult.classification_decision_result
  ) {
    return (
      <p className="agent-chat-response">
        {taskResult.classification_decision_result.message}
      </p>
    );
  }
  if (
    taskResult.response_type === 'structured_extraction'
    && taskResult.structured_extraction_result
  ) {
    return (
      <StructuredExtractionReceipt
        result={taskResult.structured_extraction_result}
        token={token}
      />
    );
  }
  if (
    taskResult.response_type === 'field_table'
    && taskResult.field_table_result
  ) {
    return wrapFileTask(<FieldTableReceipt result={taskResult.field_table_result} />);
  }
  if (
    taskResult.response_type === 'evidence_answer'
    && taskResult.evidence_answer_result
  ) {
    const evidenceDetails = (
      <>
        <EvidenceAnswerReceipt
          result={taskResult.evidence_answer_result}
          onOpenDocument={onOpenDocument}
        />
        {/* 已核实的部分答案可以先显示，后续文件选择仍使用原有确认入口。 */}
        {taskResult.file_selection_result && token ? (
          <FileSelectionReceipt
            result={taskResult.file_selection_result}
            token={token}
            onOpenDocument={onOpenDocument}
            onResolved={onFollowupResult}
          />
        ) : null}
        {!presentation ? <SearchContextSummary context={taskResult.search_context} /> : null}
      </>
    );
    return wrapFileTask(evidenceDetails);
  }
  if (
    taskResult.response_type === 'file_selection'
    && taskResult.file_selection_result
    && token
  ) {
    return (
      <FileSelectionReceipt
        result={taskResult.file_selection_result}
        token={token}
        onOpenDocument={onOpenDocument}
        onResolved={onFollowupResult}
      />
    );
  }
  if (
    taskResult.response_type === 'file_search_results' &&
    taskResult.file_search_result
  ) {
    if (taskResult.file_search_result.files.length === 0) {
      // 无结果时只给出可执行的澄清提示，避免把“没有找到”包装成一个空结果大卡片。
      return (
        <p className="search-results-empty search-results-empty--inline">
          {taskResult.file_search_result.user_message
            || '没有找到相关文件，请再精确或确认一下查询条件。'}
        </p>
      );
    }
    const searchDetails = (
      <>
        <SearchResultsReceipt
          result={taskResult.file_search_result}
          attachments={attachments}
          showSummary={!presentation}
          onOpenAttachment={onOpenAttachment}
          onOpenDocument={onOpenDocument}
        />
        {!presentation ? <SearchContextSummary context={taskResult.search_context} /> : null}
      </>
    );
    return wrapFileTask(searchDetails);
  }
  if (
    taskResult.response_type === 'file_search_clarification'
    && taskResult.file_search_clarification_result
    && token
  ) {
    return (
      <FileSearchClarificationCard
        result={taskResult.file_search_clarification_result}
        token={token}
        onResolved={onFollowupResult}
      />
    );
  }
  if (
    taskResult.response_type === 'trash_restore_selection'
    && taskResult.trash_restore_result
    && token
  ) {
    return <TrashRestoreSelectionCard result={taskResult.trash_restore_result} token={token} />;
  }
  if (operationPlan && token) {
    return (
      <>
        <OperationPlanCard
          plan={operationPlan}
          token={token}
          onConfirmed={async () => {
            setOperationPlan(await getOperationPlan(token, operationPlan.id));
            await onOperationConfirmed?.();
          }}
        />
        {classificationCards}
      </>
    );
  }

  if (taskResult.response_type === 'text') {
    const textResult = taskResult.final_response ? (
      <p className="agent-chat-response">{taskResult.final_response}</p>
    ) : undefined;
    return presentation ? wrapFileTask(textResult) : (textResult ?? null);
  }

  if (results.length === 0) {
    if (managedFileResult) {
      const managedFiles = managedFileResult.files.length > 0 ? (
        <ManagedFileTreeReceipt
          files={managedFileResult.files}
          rootLabel={
            managedFileResult.root_display_name
            || managedFileResult.root_key
            || '全部受管目录'
          }
          showSummary={!presentation}
          onOpenManagedFile={onOpenManagedFile}
        />
      ) : undefined;
      return wrapFileTask(managedFiles);
    }
    // 纯聊天、分类汇总、历史分类读取等任务没有逐文件处理结果时，只展示 Agent 文本回复。
    return taskResult.final_response ? (
      <p className="agent-chat-response">{taskResult.final_response}</p>
    ) : null;
  }

  if (
    taskResult.display_mode === 'classification_cards'
    && pendingDecisions.length === 0
  ) {
    // 分类任务只展示逐文件卡；完整分类证据继续留在后端审计，不在聊天流重复铺成长文本。
    return classificationCards;
  }

  return (
    presentation ? wrapFileTask(
      <>
        {pendingDecisions.length > 0 ? <PendingDecisionList decisions={pendingDecisions} /> : null}

        {taskResult.final_response ? (
          <p className="agent-final-response">{taskResult.final_response}</p>
        ) : null}

        {classificationCards ?? (results.length > 0 ? (
          <div className="document-result-list">
            {results.map((result, index) => (
              <DocumentResultCard
                attachment={findAttachmentByDocumentId(attachments, result.document_id)}
                index={index + 1}
                key={`${result.document_id}-${index}`}
                result={result}
                token={token}
                agentRunId={taskResult.task_id}
                onOpenDocument={onOpenDocument}
                onOpenFile={onOpenAttachment}
              />
            ))}
          </div>
        ) : null)}
      </>
    ) : <section className="agent-run-receipt">
      <div className="agent-run-summary">
        <div>
          <strong>
            {pendingDecisions.length > 0 ? <AlertCircle size={18} /> : <CheckCircle2 size={18} />}
            已处理 {taskResult.processed_count || results.length} 个文件
          </strong>
          {pendingDecisions.length > 0 ? <span>{pendingDecisions.length} 个文件需要确认</span> : null}
        </div>
      </div>

      {pendingDecisions.length > 0 ? <PendingDecisionList decisions={pendingDecisions} /> : null}

      {/* 逐文件卡说明处理明细，final_response 仍是用户可读的总体回执，不能因存在卡片而被隐藏。 */}
      {taskResult.final_response ? (
        <p className="agent-final-response">{taskResult.final_response}</p>
      ) : null}

      {classificationCards ?? (results.length > 0 ? (
        <div className="document-result-list">
          {results.map((result, index) => (
            <DocumentResultCard
              attachment={findAttachmentByDocumentId(attachments, result.document_id)}
              index={index + 1}
              key={`${result.document_id}-${index}`}
              result={result}
              token={token}
              agentRunId={taskResult.task_id}
              onOpenDocument={onOpenDocument}
              onOpenFile={onOpenAttachment}
            />
          ))}
        </div>
      ) : null)}
    </section>
  );
}

function PendingDecisionList({ decisions }: { decisions: Array<Record<string, unknown>> }) {
  // 待确认卡只给出用户决策语义，不展示内部计划、Tool 或物理路径。
  return (
    <div className="task-pending-decisions">
      {decisions.map((decision, index) => {
        const message = String(decision.message || '这个文件需要你确认后才能继续整理。');
        const choices = Array.isArray(decision.allowed_decisions)
          ? decision.allowed_decisions.map((item) => decisionLabel(String(item)))
          : [];
        return (
          <article className="task-pending-decision" key={`${String(decision.working_copy_id || '')}-${index}`}>
            <strong>需要确认</strong>
            <p>{message}</p>
            {choices.length > 0 ? <span>可选处理方式：{choices.join('、')}</span> : null}
            {decision.reason === 'FILENAME_CONFLICT' ? (
              <small>请直接回复“同时保留”“保留已有文件”“用新文件替换已有文件”或“删除已有文件”。</small>
            ) : null}
          </article>
        );
      })}
    </div>
  );
}

function decisionLabel(value: string): string {
  // 后端使用稳定枚举审计，普通用户只看到自然语言选项。
  const labels: Record<string, string> = {
    KEEP_BOTH: '同时保留',
    KEEP_EXISTING: '保留已有文件',
    REPLACE_EXISTING_WORKING_COPY: '用新文件替换已有工作副本',
    DELETE_EXISTING_WORKING_COPY: '删除已有工作副本',
    CONFIRM_CURRENT_NAME: '保留当前文件名',
    PROVIDE_NEW_NAME: '告诉我新的文件名',
    REQUEST_RENAME_PLAN: '查看重命名计划',
    KEEP_CURRENT_NAME: '保留当前文件名',
    UPLOAD_READABLE_COPY: '上传可读取版本',
  };
  return labels[value] || value;
}

function SearchContextSummary({
  context,
}: {
  context: TaskResult['search_context'];
}) {
  // 只展示后端确认后的查询条件和轮次结果，不展示 Planner、Skill 或 Tool 名称。
  if (!context || context.effective_conditions.length === 0) {
    return null;
  }
  const statusLabels: Record<string, string> = {
    APPLIED: '已应用',
    SEMANTIC_ONLY: '用于语义匹配',
    RELAXED: '已放宽',
    UNSUPPORTED: '当前无法硬过滤',
    REJECTED: '未采用',
  };
  return (
    <details className="search-context-summary">
      <summary>本次查找采用的条件</summary>
      <ul>
        {context.effective_conditions.map((condition, index) => (
          <li key={`${condition.label}-${condition.value}-${index}`}>
            <span>{condition.label}：{condition.value}</span>
            <em>{statusLabels[condition.status] || condition.status}</em>
          </li>
        ))}
      </ul>
      {context.attempts.length > 1 ? (
        <>
          <p>系统共进行了 {context.attempts.length} 轮查找，并根据上一轮结果调整了后续条件：</p>
          <ol>
            {context.attempts.map((attempt, index) => (
              <li key={`${attempt.query}-${index}`}>
                第 {index + 1} 轮“{attempt.query}”：返回 {attempt.result_count} 个结果
              </li>
            ))}
          </ol>
        </>
      ) : null}
    </details>
  );
}

type ManagedFileTreeNode = {
  // 目录树只用于前端展示，不代表服务端真实文件系统路径。
  directories: Map<string, ManagedFileTreeNode>;
  files: ManagedFileResult[];
};

type ManagedFileTreeReceiptProps = {
  // 普通用户只看到业务名称；安全定位仍由每个文件的 root_key + relative_path 完成。
  rootLabel: string;
  files: ManagedFileResult[];
  showSummary?: boolean;
  onOpenManagedFile?: (file: ManagedFileResult) => void;
};

function ManagedFileTreeReceipt({
  rootLabel,
  files,
  showSummary = true,
  onOpenManagedFile,
}: ManagedFileTreeReceiptProps) {
  // 受管文件结果按目录树展示，点击文件时复用 ChatPage 的 Blob 预览/下载流程。
  const tree = buildManagedFileTree(files);
  return (
    <section className="managed-file-tree-card">
      {showSummary ? (
        <div className="managed-file-tree-summary">
          <strong>{rootLabel} 下共有 {files.length} 个文件</strong>
        </div>
      ) : null}
      <div className="managed-file-tree">
        <ManagedFileTreeNodeView
          depth={0}
          node={tree}
          onOpenManagedFile={onOpenManagedFile}
        />
      </div>
    </section>
  );
}

function ManagedFileTreeNodeView({
  node,
  depth,
  onOpenManagedFile,
}: {
  node: ManagedFileTreeNode;
  depth: number;
  onOpenManagedFile?: (file: ManagedFileResult) => void;
}) {
  // 子节点排序只影响展示稳定性，不改变后端返回的检索语义。
  const directories = Array.from(node.directories.entries()).sort(([left], [right]) => left.localeCompare(right));
  const files = [...node.files].sort((left, right) => left.filename.localeCompare(right.filename));
  return (
    <>
      {directories.map(([name, child]) => (
        <div className="managed-file-tree-group" key={`${depth}-${name}`}>
          <div className="managed-file-tree-row managed-file-tree-folder" style={{ paddingLeft: `${depth * 18}px` }}>
            <Folder size={15} />
            <span>{name}</span>
          </div>
          <ManagedFileTreeNodeView
            depth={depth + 1}
            node={child}
            onOpenManagedFile={onOpenManagedFile}
          />
        </div>
      ))}
      {files.map((file) => (
        <button
          className="managed-file-tree-row managed-file-tree-file"
          disabled={!onOpenManagedFile || file.status === 'MISSING'}
          key={`${file.root_key}-${file.relative_path}`}
          onClick={() => onOpenManagedFile?.(file)}
          style={{ paddingLeft: `${depth * 18}px` }}
          type="button"
        >
          <FileText size={15} />
          <span>{file.filename}</span>
          <em>{formatFileSize(file.size_bytes)}</em>
        </button>
      ))}
    </>
  );
}

function buildManagedFileTree(files: ManagedFileResult[]): ManagedFileTreeNode {
  // 后端只返回相对路径；前端用它构造展示树，不推断真实服务器路径。
  const root: ManagedFileTreeNode = { directories: new Map(), files: [] };
  for (const file of files) {
    const parts = file.relative_path.split('/').filter(Boolean);
    let cursor = root;
    for (const part of parts.slice(0, -1)) {
      let child = cursor.directories.get(part);
      if (!child) {
        child = { directories: new Map(), files: [] };
        cursor.directories.set(part, child);
      }
      cursor = child;
    }
    cursor.files.push(file);
  }
  return root;
}

function isPersistedOperationPlanId(planId: string): boolean {
  // 仅真实 UUID 才访问详情接口，避免 operation-plan-pending 等占位值触发 404。
  return CHANGESET_ID_PATTERN.test(planId);
}
