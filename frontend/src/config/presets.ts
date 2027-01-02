import type { IdentityContext } from '../types/rag';

export interface IdentityPreset {
  id: string;
  label: string;
  shortLabel: string;
  initials: string;
  description: string;
  user_id: string;
  tenant_id: string;
  principals: string[];
  tone: 'lime' | 'ink' | 'slate' | 'emerald' | 'info' | 'amber';
}

export const IDENTITY_PRESETS: IdentityPreset[] = [
  {
    id: 'alice',
    label: 'Alice',
    shortLabel: 'Alice',
    initials: 'AL',
    description: 'acme · staff + hr',
    user_id: 'alice',
    tenant_id: 'acme',
    principals: ['group:staff', 'group:hr'],
    tone: 'lime',
  },
  {
    id: 'bob',
    label: 'Bob',
    shortLabel: 'Bob',
    initials: 'BO',
    description: 'acme · staff + engineering',
    user_id: 'bob',
    tenant_id: 'acme',
    principals: ['group:staff', 'group:engineering'],
    tone: 'ink',
  },
  {
    id: 'hr-default',
    label: 'HR Default',
    shortLabel: 'HR',
    initials: 'HR',
    description: 'acme · hr only',
    user_id: 'hr-default',
    tenant_id: 'acme',
    principals: ['group:hr'],
    tone: 'emerald',
  },
  {
    id: 'finance',
    label: 'Finance',
    shortLabel: 'Fin',
    initials: 'FI',
    description: 'acme · staff + finance',
    user_id: 'finance',
    tenant_id: 'acme',
    principals: ['group:staff', 'group:finance'],
    tone: 'info',
  },
  {
    id: 'auditor',
    label: 'Auditor',
    shortLabel: 'Aud',
    initials: 'AU',
    description: 'acme · role:auditor',
    user_id: 'auditor',
    tenant_id: 'acme',
    principals: ['role:auditor'],
    tone: 'amber',
  },
  {
    id: 'globex',
    label: 'Globex',
    shortLabel: 'Glx',
    initials: 'GX',
    description: 'globex · staff (cross-tenant)',
    user_id: 'globex',
    tenant_id: 'globex',
    principals: ['group:staff'],
    tone: 'slate',
  },
];

export function applyIdentityPreset(
  current: IdentityContext,
  preset: IdentityPreset
): IdentityContext {
  return {
    ...current,
    user_id: preset.user_id,
    tenant_id: preset.tenant_id,
    principals: [...preset.principals],
  };
}

export function matchesPreset(identity: IdentityContext, preset: IdentityPreset): boolean {
  if (identity.tenant_id !== preset.tenant_id) return false;
  if (identity.user_id !== preset.user_id) return false;
  const a = [...identity.principals].sort().join('|');
  const b = [...preset.principals].sort().join('|');
  return a === b;
}
