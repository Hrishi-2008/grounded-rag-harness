import React, { useMemo, useState } from 'react';
import { Check, Copy } from 'lucide-react';

function highlightJson(raw: string): string {
  const escaped = raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  return escaped.replace(
    /("(\\u[a-zA-Z0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)/g,
    (match) => {
      if (match.startsWith('"')) {
        if (match.endsWith(':')) {
          return `<span class="json-key">${match}</span>`;
        }
        return `<span class="json-str">${match}</span>`;
      }
      if (match === 'true' || match === 'false') {
        return `<span class="json-bool">${match}</span>`;
      }
      if (match === 'null') {
        return `<span class="json-null">${match}</span>`;
      }
      return `<span class="json-num">${match}</span>`;
    }
  );
}

export const JsonViewer: React.FC<{ data: unknown; title?: string; maxHeight?: number }> = ({
  data,
  title,
  maxHeight = 400,
}) => {
  const [copied, setCopied] = useState(false);
  const raw = useMemo(() => JSON.stringify(data, null, 2), [data]);
  const html = useMemo(() => highlightJson(raw), [raw]);

  const handleCopy = () => {
    navigator.clipboard?.writeText(raw).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };

  return (
    <div className="json-viewer">
      {title && (
        <div className="json-viewer-head">
          <span className="mono json-viewer-title">{title}</span>
          <button type="button" className="btn btn-sm btn-ghost json-copy-btn" onClick={handleCopy}>
            {copied ? <Check size={13} strokeWidth={2} /> : <Copy size={13} strokeWidth={1.75} />}
            {copied ? 'Copied' : 'Copy JSON'}
          </button>
        </div>
      )}
      <pre
        className="json-box"
        style={{ maxHeight }}
        dangerouslySetInnerHTML={{ __html: html }}
      />
    </div>
  );
};
