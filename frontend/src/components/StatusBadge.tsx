import React from 'react';

type Tone = 'emerald' | 'amber' | 'rose' | 'cyan' | 'indigo' | 'slate';

const STATUS_TONE: Record<string, Tone> = {
  ACTIVE: 'emerald',
  VERIFIED: 'emerald',
  activated: 'emerald',
  replaced: 'cyan',
  approved: 'emerald',
  completed: 'emerald',
  pass: 'emerald',
  ok: 'emerald',
  PARTIAL: 'amber',
  STAGING: 'cyan',
  RECEIVED: 'slate',
  ENRICHED: 'cyan',
  CHUNKED: 'cyan',
  EMBEDDED: 'indigo',
  SUPERSEDED: 'slate',
  draft: 'amber',
  external: 'indigo',
  archived: 'slate',
  duplicate: 'slate',
  held: 'amber',
  warn: 'amber',
  ABSTAINED: 'amber',
  QUARANTINED: 'rose',
  quarantined: 'rose',
  rejected: 'rose',
  DENIED: 'rose',
  ERROR: 'rose',
  error: 'rose',
  fail: 'rose',
  denied: 'rose',
  DELETED: 'rose',
  EMBED_FAILED: 'rose',
  INDEX_FAILED: 'rose',
  skipped: 'slate',
  empty: 'amber',
};

export const StatusBadge: React.FC<{ value: string; tone?: Tone; dot?: boolean }> = ({
  value,
  tone,
  dot = false,
}) => {
  const resolved = tone ?? STATUS_TONE[value] ?? 'slate';
  return (
    <span className={`badge badge-${resolved}`}>
      {dot && (
        <span
          style={{
            width: 6,
            height: 6,
            borderRadius: '50%',
            background: 'currentColor',
            display: 'inline-block',
          }}
        />
      )}
      {value}
    </span>
  );
};
