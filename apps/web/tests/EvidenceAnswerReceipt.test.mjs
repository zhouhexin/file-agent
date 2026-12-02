// 用真实回执组件核对已确认缺失的清单，并兼容未提供清单的历史消息。
import assert from 'node:assert/strict';
import test from 'node:test';

import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

test('证据回执保留正文和引用，只列出后端确认的缺失项', async () => {
  const vite = await createServer({ logLevel: 'silent', server: { middlewareMode: true } });
  try {
    const { EvidenceAnswerReceipt } = await vite.ssrLoadModule('/src/features/chat/EvidenceAnswerReceipt.tsx');
    const result = {
      answer: '培训对象为各学院辅导员。',
      limitations: [],
      files: [{
        document_id: 'doc-1',
        filename: '培训通知.docx',
        category_labels: [],
        availability: 'AVAILABLE',
        evidence_items: [{ page_number: 1, quote: '参训对象：各学院辅导员。' }],
      }],
    };
    const markup = (data) => renderToStaticMarkup(React.createElement(EvidenceAnswerReceipt, { result: data }));
    const html = markup({ ...result, missing_requirements: ['每人培训费'] });
    assert.match(html, /培训对象为各学院辅导员。/);
    assert.match(html, /本次证据未找到依据/);
    assert.match(html, /<li>每人培训费<\/li>/);
    assert.match(html, /参训对象：各学院辅导员。/);
    assert.doesNotMatch(markup(result), /本次证据未找到依据/);
  } finally {
    await vite.close();
  }
});
