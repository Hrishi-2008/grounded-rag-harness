import type { ComponentId } from '../types/rag';

export interface ComponentOwner {
  id: Exclude<ComponentId, 'BASE'>;
  name: string;
  role: string;
  owner: string;
  summary: string;
  initials: string;
}

/**
 * Edit `owner` values below to fill in the project team's names.
 * Shared between the dashboard Overview (/app) and the landing page (/).
 */
export const COMPONENT_OWNERS: ComponentOwner[] = [
  {
    id: 'A',
    name: 'Component A',
    role: 'Ingestion & Protection',
    owner: 'Add name',
    summary: 'Validates uploads, scans malware, runs OCR, redacts PII, emits NormalizedDocument v1.0.',
    initials: 'A',
  },
  {
    id: 'B',
    name: 'Component B',
    role: 'Indexing & ACL Storage',
    owner: 'Add name',
    summary: 'Chunks with exact code-point origins, embeds vectors, enforces tenant & ACL inside search.',
    initials: 'B',
  },
  {
    id: 'C',
    name: 'Component C',
    role: 'Query & Retrieval',
    owner: 'Add name',
    summary: 'Normalizes queries, plans hybrid search, fuses keyword + vector rankings via RRF.',
    initials: 'C',
  },
  {
    id: 'D',
    name: 'Component D',
    role: 'Evidence Assessment',
    owner: 'Add name',
    summary: 'Runs 8-stage reranking, authority checks, conflict detection, and emits SupportMap.',
    initials: 'D',
  },
  {
    id: 'E',
    name: 'Component E',
    role: 'Controller & Release Gate',
    owner: 'Add name',
    summary: 'Bounds retries, verifies digests/offsets/grants fail-closed, commits audited receipts.',
    initials: 'E',
  },
];
