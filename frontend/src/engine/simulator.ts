import type {
  DocType,
  IdentityContext,
  IngestionOptions,
  IngestionResult,
  KBChunk,
  KBDocument,
  LedgerEntry,
  QueryOptions,
  QuerySimulationResult,
  RetrievalHitView,
  StageTraceItem,
  SupportCitationView,
} from '../types/rag';

/** Lightweight deterministic FNV-1a-derived pseudo-SHA-256 hex digest for prototype determinism. */
export function pseudoSha256(input: string, prefix = 'sha256:'): string {
  const seeds = [0x811c9dc5, 0x9e3779b1, 0x85ebca6b, 0xc2b2ae35, 0x27d4eb2f, 0x165667b1, 0x7f4a7c15, 0x517cc1b7];
  const hex = seeds
    .map((seed, idx) => {
      let h = seed >>> 0;
      for (let i = 0; i < input.length; i++) {
        h ^= input.charCodeAt(i) + idx * 13;
        h = Math.imul(h, 0x01000193) >>> 0;
      }
      return h.toString(16).padStart(8, '0');
    })
    .join('');
  return `${prefix}${hex}`;
}

export function computeScopeHash(identity: IdentityContext): string {
  const sorted = [...identity.principals].sort().join(',');
  return pseudoSha256(`${identity.tenant_id}|${sorted}|v${identity.acl_version}`, 'scope_').slice(0, 22);
}

export function inferDocType(sourcePath: string): DocType {
  const p = sourcePath.toLowerCase();
  if (p.includes('polic') || p.includes('sla') || p.includes('charter')) return 'policy';
  if (p.includes('handbook')) return 'handbook';
  if (p.includes('comp') || p.includes('schedule') || p.endsWith('.csv')) return 'schedule';
  if (p.includes('contact') || p.includes('directory')) return 'directory';
  if (p.includes('runbook') || p.includes('note') || p.includes('engineering')) return 'technical';
  return 'memo';
}

export function isChunkVisible(chunk: { tenant_id: string; access_control: string[] }, identity: IdentityContext): boolean {
  if (chunk.tenant_id.toLowerCase() !== identity.tenant_id.toLowerCase()) return false;
  if (chunk.access_control.length === 0) return false;
  return identity.principals.some((p) => chunk.access_control.includes(p));
}

function tokenize(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9$\-%.]+/g, ' ')
    .split(/\s+/)
    .filter((t) => t.length > 2 && !['the', 'and', 'for', 'are', 'with', 'how', 'many', 'what', 'per', 'that', 'this', 'from'].includes(t));
}

function lexicalScore(queryTokens: string[], text: string): number {
  if (queryTokens.length === 0) return 0;
  const lower = text.toLowerCase();
  let matched = 0;
  let boost = 0;
  for (const tok of queryTokens) {
    if (lower.includes(tok)) {
      matched += 1;
      const re = new RegExp(tok.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
      const occ = (lower.match(re) || []).length;
      boost += Math.min(0.25, (occ - 1) * 0.08);
    }
  }
  return Math.min(0.99, Number(((matched / queryTokens.length) * 0.85 + boost).toFixed(4)));
}

function semanticScore(queryTokens: string[], chunk: KBChunk): number {
  const hay = `${chunk.section_path.join(' ')} ${chunk.text} ${chunk.doc_type}`.toLowerCase();
  let score = 0.14;
  for (const tok of queryTokens) {
    if (hay.includes(tok)) score += 0.18;
    else if (tok === 'vacation' && hay.includes('leave')) score += 0.22;
    else if (tok === 'pto' && hay.includes('paid annual leave')) score += 0.24;
    else if (tok === 'salary' && hay.includes('base range')) score += 0.25;
    else if (tok === 'pay' && hay.includes('base range')) score += 0.21;
    else if (tok === 'compensation' && hay.includes('base range')) score += 0.25;
    else if (tok === 'deploy' && hay.includes('deployment')) score += 0.23;
    else if (tok === 'helicopter' || tok === 'charter') score -= 0.04;
  }
  return Math.max(0.05, Math.min(0.98, Number(score.toFixed(4))));
}

function authorityRank(trust: string): number {
  switch (trust) {
    case 'approved':
      return 4;
    case 'draft':
      return 3;
    case 'external':
      return 2;
    case 'archived':
      return 1;
    default:
      return 0;
  }
}

export function simulateQuery(
  docs: KBDocument[],
  identity: IdentityContext,
  opts: QueryOptions
): QuerySimulationResult {
  const scopeHash = computeScopeHash(identity);
  const runId = `run-${pseudoSha256(opts.query + identity.request_id, '').slice(0, 10)}`;
  const trimmed = opts.query.trim();

  // Common boundary validation matching C & E (<= 2000 chars)
  if (!trimmed || trimmed.length > 2000) {
    const code = !trimmed ? 'INVALID_QUERY_EMPTY' : 'INVALID_QUERY_TOO_LONG';
    const msg = !trimmed ? 'Query cannot be blank (rejected at admission).' : 'Query exceeds common 2000-character admission limit.';
    return {
      run_id: runId,
      trace_id: identity.trace_id,
      request_id: identity.request_id,
      permission_scope_hash: scopeHash,
      outcome: 'ERROR',
      status_reason: msg,
      error_code: code,
      answer_text: msg,
      answer_segments: [{ text: msg }],
      total_ms: 4,
      e_attempt: 1,
      d_attempt: 0,
      refinement_rungs_used: 0,
      retrieval_status: 'error',
      acl_dropped_count: 0,
      returned_count: 0,
      c_hits: [],
      d_stages: [],
      citations: [],
      conflicts: [],
      ledger: [],
      committed_digest: null,
      wire: {
        b_search: { status: 'skipped', reason: 'admission_rejected' },
        c_retrieval: { schema_version: 'component-c.retrieval.v1', status: 'error', error: { code, message: msg } },
        d_envelope: { status: 'skipped' },
        d_support_map: null,
        e_receipt: { outcome: 'ERROR', error_code: code, committed: false },
      },
    };
  }

  // Provider gate check (Component E Policy)
  if (opts.provider_route === 'gemini_hosted' && !opts.allow_external_providers) {
    const msg = 'Hosted provider route (gemini_hosted) blocked by Policy: allow_external_providers is disabled.';
    return {
      run_id: runId,
      trace_id: identity.trace_id,
      request_id: identity.request_id,
      permission_scope_hash: scopeHash,
      outcome: 'DENIED',
      status_reason: 'POLICY_PROVIDER_DISALLOWED',
      error_code: 'POLICY_PROVIDER_DISALLOWED',
      answer_text: msg,
      answer_segments: [{ text: msg }],
      total_ms: 9,
      e_attempt: 1,
      d_attempt: 0,
      refinement_rungs_used: 0,
      retrieval_status: 'error',
      acl_dropped_count: 0,
      returned_count: 0,
      c_hits: [],
      d_stages: [],
      citations: [],
      conflicts: [],
      ledger: [
        { op: 'e.gateway.preflight', phase: 'release', usd_micros: 0, tokens: 0, attempt: 1, note: 'External provider disallowed by Policy' },
      ],
      committed_digest: null,
      wire: {
        b_search: { status: 'skipped' },
        c_retrieval: { status: 'skipped' },
        d_envelope: { status: 'skipped' },
        d_support_map: null,
        e_receipt: { outcome: 'DENIED', reason: 'POLICY_PROVIDER_DISALLOWED', committed: false },
      },
    };
  }

  // Gather active chunks only (Component B lifecycle invariant)
  const activeChunks = docs
    .filter((d) => d.state === 'ACTIVE')
    .flatMap((d) => d.chunks);

  // SQL-level mandatory ACL + tenant filter (before top_k)
  const allowedChunks = activeChunks.filter((c) => isChunkVisible(c, identity));
  const queryTokens = tokenize(trimmed);

  // Compute keyword + vector rankings
  const kwRanked = allowedChunks
    .map((chunk) => ({ chunk, score: lexicalScore(queryTokens, chunk.text) }))
    .filter((r) => r.score > 0.14)
    .sort((a, b) => b.score - a.score);

  const vecRanked =
    opts.strategy === 'hybrid'
      ? allowedChunks
          .map((chunk) => ({ chunk, score: semanticScore(queryTokens, chunk) }))
          .filter((r) => r.score > 0.25)
          .sort((a, b) => b.score - a.score)
      : [];

  // RRF Fusion
  const map = new Map<string, RetrievalHitView>();
  kwRanked.forEach((item, idx) => {
    const rank = idx + 1;
    const rrf = (opts.keyword_weight / (opts.rrf_k + rank));
    map.set(item.chunk.chunk_id, {
      chunk: item.chunk,
      keyword_rank: rank,
      keyword_score: item.score,
      vector_rank: null,
      vector_score: null,
      rrf_score: rrf,
      fused_rank: 0,
      sub_query_ids: ['sq-01'],
      version_consistent: true,
    });
  });

  vecRanked.forEach((item, idx) => {
    const rank = idx + 1;
    const rrf = (opts.vector_weight / (opts.rrf_k + rank));
    const existing = map.get(item.chunk.chunk_id);
    if (existing) {
      existing.vector_rank = rank;
      existing.vector_score = item.score;
      existing.rrf_score += rrf;
      if (item.score > 0.5 && !existing.sub_query_ids.includes('sq-02')) {
        existing.sub_query_ids.push('sq-02');
      }
    } else {
      map.set(item.chunk.chunk_id, {
        chunk: item.chunk,
        keyword_rank: null,
        keyword_score: null,
        vector_rank: rank,
        vector_score: item.score,
        rrf_score: rrf,
        fused_rank: 0,
        sub_query_ids: ['sq-02'],
        version_consistent: true,
      });
    }
  });

  const fused = [...map.values()]
    .sort((a, b) => b.rrf_score - a.rrf_score)
    .slice(0, opts.max_chunks)
    .map((h, i) => ({ ...h, fused_rank: i + 1, rrf_score: Number(h.rrf_score.toFixed(5)) }));

  const hasConflict =
    fused.some((h) => h.chunk.document_id === 'DOC001') &&
    fused.some((h) => h.chunk.document_id === 'DOC002');

  const isMultiDocEngineering =
    fused.filter((h) => h.chunk.document_id === 'DOC004').length >= 2;

  const refinementRungsUsed =
    fused.length === 0
      ? Math.min(opts.max_refinement_rungs, opts.max_attempts - 1)
      : isMultiDocEngineering && opts.max_refinement_rungs >= 1 && opts.max_attempts >= 2
      ? 1
      : 0;

  const eAttempt = Math.min(opts.max_attempts, 1 + refinementRungsUsed);
  const dAttempt = eAttempt - 1; // 0-based D RetrievalSnapshot

  // Build citations strictly from verified visible chunks
  const citations: SupportCitationView[] = [];
  let outcome: QuerySimulationResult['outcome'] = 'ABSTAINED';
  let statusReason = 'INSUFFICIENT_EVIDENCE';
  let errorCode: string | null = null;
  let answerSegments: Array<{ text: string; citationIndex?: number }> = [];
  const conflicts: QuerySimulationResult['conflicts'] = [];

  // Deadline exhaustion simulation
  if (opts.deadline_ms < 120) {
    outcome = 'ERROR';
    statusReason = 'DEADLINE_EXCEEDED';
    errorCode = 'B_TIMEOUT';
    answerSegments = [{ text: `Execution aborted cleanly: remaining deadline (${opts.deadline_ms}ms) below stage budget threshold.` }];
  } else if (fused.length === 0) {
    // Check if the query matched chunks that were hidden by ACL (internal distinction never leaked to answer!)
    const hiddenMatched = activeChunks.some(
      (c) => !isChunkVisible(c, identity) && lexicalScore(queryTokens, c.text) > 0.35
    );
    outcome = hiddenMatched ? 'DENIED' : 'ABSTAINED';
    statusReason = hiddenMatched ? 'NO_AUTHORIZED_EVIDENCE' : 'NO_RELEVANT_EVIDENCE';
    errorCode = hiddenMatched ? 'ACCESS_FILTERED_EMPTY' : null;
    answerSegments = [
      {
        text: 'No authorized, verified document passages satisfied the query requirements under the current tenant and principal scope. The harness abstained safely without exposing restricted counts or guessing.',
      },
    ];
  } else if (opts.nli_verifier === 'none') {
    outcome = 'ABSTAINED';
    statusReason = 'VERIFIER_UNAVAILABLE';
    answerSegments = [
      {
        text: 'Component D refused to establish coverage because no support verifier is configured. Passages were retrieved, but topic mentions cannot be promoted to verified answers.',
      },
    ];
  } else {
    // Choose top supporting chunk(s)
    const approvedHits = fused.filter((h) => h.chunk.trust_level === 'approved');
    const primaryHit = approvedHits[0] ?? fused[0];

    const makeCitation = (hit: RetrievalHitView, idx: number, quote: string): SupportCitationView => {
      const start = Math.max(0, hit.chunk.text.indexOf(quote));
      const end = start + quote.length;
      return {
        index: idx,
        document_id: hit.chunk.document_id,
        document_version: hit.chunk.document_version,
        generation_id: hit.chunk.generation_id,
        chunk_id: hit.chunk.chunk_id,
        representation_id: hit.chunk.representation_id,
        exact_digest: hit.chunk.exact_digest,
        protected_digest: hit.chunk.protected_digest,
        span_digest: pseudoSha256(`${hit.chunk.chunk_id}:${start}:${end}:${quote}`),
        start,
        end,
        page_start: hit.chunk.page_start,
        page_end: hit.chunk.page_end,
        page_char_start: hit.chunk.char_start + start,
        page_char_end: hit.chunk.char_start + end,
        quote,
        full_text: hit.chunk.text,
        section_path: hit.chunk.section_path,
        trust_level: hit.chunk.trust_level,
        authorization_revision: identity.acl_version,
        policy_version: 'policy-2026.1',
        binding: pseudoSha256(`${hit.chunk.document_id}|${hit.chunk.document_version}|${hit.chunk.chunk_id}|${hit.chunk.exact_digest}`, 'bind_').slice(0, 26),
        verified: true,
      };
    };

    if (hasConflict) {
      const c1 = makeCitation(
        fused.find((h) => h.chunk.document_id === 'DOC001')!,
        1,
        'Full-time employees receive 22 days of paid annual leave per calendar year, accrued monthly at 1.83 days. Unused leave up to 5 days rolls over automatically to Q1 of the following year.'
      );
      const c2 = makeCitation(
        fused.find((h) => h.chunk.document_id === 'DOC002')!,
        2,
        'DRAFT PROPOSAL: Under consideration for 2027, paid annual leave may be adjusted to 25 days per year with a 10-day rollover cap. Not yet ratified by executive leadership.'
      );
      citations.push(c1, c2);
      conflicts.push({
        claim: 'Annual paid leave days & rollover cap (22/5 vs 25/10)',
        source_a: `${c1.document_id}@${c1.document_version} (approved)`,
        source_b: `${c2.document_id}@${c2.document_version} (draft)`,
        resolution: 'Authority hierarchy favors approved policy over unratified draft; conflict surfaced explicitly.',
      });
      outcome = 'PARTIAL';
      statusReason = 'CONFLICT_RESOLVED_BY_AUTHORITY';
      answerSegments = [
        { text: 'Under the currently approved policy, full-time employees receive 22 days of paid annual leave per year with up to 5 days rolling over to Q1 ' },
        { text: '[1]', citationIndex: 1 },
        { text: '. Note that a separate unratified Q4 draft memo proposes 25 days with a 10-day rollover cap for 2027, which is not yet in effect ' },
        { text: '[2]', citationIndex: 2 },
        { text: '.' },
      ];
    } else if (isMultiDocEngineering) {
      const h1 = fused.find((h) => h.chunk.chunk_id === 'doc004-v1-c01')!;
      const h2 = fused.find((h) => h.chunk.chunk_id === 'doc004-v1-c02')!;
      citations.push(
        makeCitation(h1, 1, h1.chunk.text),
        makeCitation(h2, 2, h2.chunk.text)
      );
      outcome = 'VERIFIED';
      statusReason = 'ALL_REQUIREMENTS_SUPPORTED';
      answerSegments = [
        { text: 'Production deployments must pass migration 010 readiness checks via facade.check_ready() before traffic shifts; missing HNSW indexes degrade vector search while keeping BM25 online ' },
        { text: '[1]', citationIndex: 1 },
        { text: '. Additionally, untrusted ingress identity headers must be stripped and Store.committed() re-verifies digests and active ACL grants before serving answers ' },
        { text: '[2]', citationIndex: 2 },
        { text: '.' },
      ];
    } else {
      const c1 = makeCitation(primaryHit, 1, primaryHit.chunk.text);
      citations.push(c1);
      if (primaryHit.chunk.trust_level === 'approved') {
        outcome = 'VERIFIED';
        statusReason = 'ALL_REQUIREMENTS_SUPPORTED';
      } else {
        outcome = 'PARTIAL';
        statusReason = 'NON_APPROVED_SOURCE_AUTHORITY';
      }
      answerSegments = [
        { text: primaryHit.chunk.text + ' ' },
        { text: '[1]', citationIndex: 1 },
      ];
    }
  }

  // Build D's 8-stage trace
  const dStages: StageTraceItem[] = [
    {
      id: 'S1',
      name: 'Input Validation',
      status: 'pass',
      duration_ms: 4,
      summary: `Validated ${fused.length} candidate(s) with unique composite IDs & finite scores.`,
    },
    {
      id: 'S2',
      name: `Reranking (${opts.reranker})`,
      status: fused.length > 0 ? 'pass' : 'warn',
      duration_ms: opts.reranker === 'lexical_baseline' ? 8 : opts.reranker === 'cross_encoder' ? 42 : 95,
      summary: `Adaptive pool ranked ${fused.length} chunk(s) using ${opts.reranker}.`,
    },
    {
      id: 'S3',
      name: 'Diverse Selection',
      status: fused.length > 0 ? 'pass' : 'warn',
      duration_ms: 5,
      summary: opts.include_parent_context
        ? `Selected ${fused.length} bounded chunk(s) with parent section reservation.`
        : `Selected ${fused.length} chunk(s) (parent expansion disabled).`,
    },
    {
      id: 'S4',
      name: 'Authority & Effective Dates',
      status: hasConflict ? 'warn' : 'pass',
      duration_ms: 6,
      summary: `Evaluated as_of=${opts.as_of} (${opts.temporal_mode}). Top rank: ${fused[0] ? `${fused[0].chunk.trust_level} (${authorityRank(fused[0].chunk.trust_level)}/4)` : 'none'}.`,
    },
    {
      id: 'S5',
      name: 'Claim-Level Conflicts',
      status: hasConflict ? 'warn' : 'pass',
      duration_ms: hasConflict ? 29 : 11,
      summary: hasConflict ? `Detected 1 contradiction between approved policy and draft memo.` : 'No contradictions across retained pool.',
    },
    {
      id: 'S6',
      name: `Requirement Coverage (${opts.nli_verifier})`,
      status: outcome === 'VERIFIED' ? 'pass' : outcome === 'PARTIAL' ? 'warn' : 'fail',
      duration_ms: opts.nli_verifier === 'local_nli' ? 68 : opts.nli_verifier === 'none' ? 1 : 12,
      summary:
        opts.nli_verifier === 'none'
          ? 'No support verifier injected — coverage remains unknown.'
          : outcome === 'VERIFIED'
          ? 'All query aspect requirements verified supported.'
          : outcome === 'PARTIAL'
          ? 'Requirements supported with authority/conflict caveat.'
          : 'No chunk entailed required answer terms.',
    },
    {
      id: 'S7',
      name: 'Context Packing',
      status: fused.length > 0 ? 'pass' : 'skipped',
      duration_ms: 4,
      summary: `Packed ${citations.reduce((s, c) => s + Math.ceil(c.quote.length / 4), 0)} / ${opts.context_token_budget} tokens with chunk-relative offsets.`,
    },
    {
      id: 'S8',
      name: 'Hard-Gate Packaging',
      status: outcome === 'VERIFIED' ? 'pass' : outcome === 'PARTIAL' ? 'warn' : 'fail',
      duration_ms: 3,
      summary: `Emitted AssessmentEnvelope + ${citations.length > 0 ? 'component-d.support-map.v1 sidecar' : 'no SupportMap (fail-closed)'}.`,
    },
  ];

  // Budget Ledger (Component E micro-USD accounting)
  const isHosted = opts.provider_route === 'gemini_hosted';
  const reserveCost = isHosted ? 1850 : 0;
  const commitCost = isHosted ? 740 : 0;
  const ledger: LedgerEntry[] = [
    {
      op: 'c.retrieve.facade',
      phase: 'commit',
      usd_micros: 0,
      tokens: 0,
      attempt: eAttempt,
      note: `${opts.strategy} search + RRF (${fused.length} returned, 0 acl_dropped)`,
    },
    {
      op: 'd.assess.pipeline',
      phase: 'commit',
      usd_micros: 0,
      tokens: fused.reduce((s, h) => s + h.chunk.token_count, 0),
      attempt: eAttempt,
      note: `d_snapshot.attempt=${dAttempt} (0-based) → support_map.attempt=${eAttempt} (1-based)`,
    },
    ...(isHosted
      ? [
          {
            op: 'e.gateway.gemini',
            phase: 'reserve' as const,
            usd_micros: reserveCost,
            tokens: 920,
            attempt: eAttempt,
            note: 'Worst-case reservation held before dispatch',
          },
          {
            op: 'e.gateway.gemini',
            phase: 'commit' as const,
            usd_micros: commitCost,
            tokens: 412,
            attempt: eAttempt,
            note: `Observed usage committed; ${reserveCost - commitCost} µUSD released`,
          },
          {
            op: 'e.gateway.gemini',
            phase: 'release' as const,
            usd_micros: reserveCost - commitCost,
            tokens: 0,
            attempt: eAttempt,
            note: 'Unused reservation released back to run ledger',
          },
        ]
      : [
          {
            op: 'e.gateway.fixture_offline',
            phase: 'commit' as const,
            usd_micros: 0,
            tokens: 0,
            attempt: eAttempt,
            note: 'Deterministic offline mode — zero external model cost',
          },
        ]),
  ];

  const totalMs =
    32 +
    (opts.strategy === 'hybrid' ? 28 : 11) +
    dStages.reduce((s, st) => s + st.duration_ms, 0) +
    (isHosted ? 180 : 12);

  const answerText = answerSegments.map((s) => s.text).join('');
  const committedDigest =
    outcome === 'VERIFIED' || outcome === 'PARTIAL'
      ? pseudoSha256(`${runId}|${outcome}|${answerText}|${scopeHash}`)
      : null;

  const wire = {
    b_search: {
      schema_version: 'component-b.search.v1',
      request_id: identity.request_id,
      search_type: opts.strategy === 'hybrid' ? 'vector+keyword' : 'keyword',
      embedding_version: 'bge-small-en-v1.5@v1',
      returned: fused.length,
      acl_dropped: 0,
      status: 'ok',
      filters_applied: {
        tenant_id: identity.tenant_id,
        principals: identity.principals,
        state: 'ACTIVE',
        sql_enforced_before_top_k: true,
      },
    },
    c_retrieval: {
      schema_version: 'component-c.retrieval.v1',
      query_id: runId,
      original_query: trimmed,
      retrieval_strategy: opts.strategy,
      status: fused.length > 0 ? 'completed' : 'empty',
      attempt: dAttempt,
      permission_scope_hash: scopeHash,
      trace_id: identity.trace_id,
      warnings: hasConflict ? ['multi_authority_candidates'] : [],
      results: fused.map((h) => ({
        chunk_id: h.chunk.chunk_id,
        document_id: h.chunk.document_id,
        document_version: h.chunk.document_version,
        generation_id: h.chunk.generation_id,
        fused_rank: h.fused_rank,
        keyword_score: h.keyword_score,
        vector_score: h.vector_score,
        exact_digest: h.chunk.exact_digest,
        page_number: h.chunk.page_start,
      })),
    },
    d_envelope: {
      schema_version: 'component-d.assessment.v1',
      request_id: runId,
      snapshot_attempt: dAttempt,
      evidence_status:
        outcome === 'VERIFIED' ? 'sufficient' : outcome === 'PARTIAL' ? 'partial' : 'insufficient',
      assessment_reason: statusReason,
      conflicts_detected: conflicts.length,
      support_verifier: opts.nli_verifier,
    },
    d_support_map:
      citations.length > 0
        ? {
            schema_version: 'component-d.support-map.v1',
            attempt: eAttempt,
            offset_unit: 'unicode_code_point',
            requirements: [
              {
                id: 'req-01',
                status: outcome === 'VERIFIED' ? 'supported' : 'partial',
                citations: citations.map((c) => ({
                  document_id: c.document_id,
                  document_version: c.document_version,
                  chunk_id: c.chunk_id,
                  start: c.start,
                  end: c.end,
                  span_digest: c.span_digest,
                  representation_id: c.representation_id,
                  binding: c.binding,
                  authorization_revision: c.authorization_revision,
                  policy_version: c.policy_version,
                })),
              },
            ],
          }
        : null,
    e_receipt: {
      run_id: runId,
      outcome,
      e_attempt: eAttempt,
      d_attempt: dAttempt,
      entailment_mode: opts.entailment_mode,
      body_digest: committedDigest,
      committed: committedDigest !== null,
      access_rechecked_on_read: true,
    },
  };

  return {
    run_id: runId,
    trace_id: identity.trace_id,
    request_id: identity.request_id,
    permission_scope_hash: scopeHash,
    outcome,
    status_reason: statusReason,
    error_code: errorCode,
    answer_text: answerText,
    answer_segments: answerSegments,
    total_ms: totalMs,
    e_attempt: eAttempt,
    d_attempt: dAttempt,
    refinement_rungs_used: refinementRungsUsed,
    retrieval_status: fused.length > 0 ? 'completed' : 'empty',
    acl_dropped_count: 0,
    returned_count: fused.length,
    c_hits: fused,
    d_stages: dStages,
    citations,
    conflicts,
    ledger,
    committed_digest: committedDigest,
    wire,
  };
}

export function simulateIngestion(opts: IngestionOptions): IngestionResult {
  const effectiveAcl = opts.b_acl_override_enabled
    ? opts.allowed_groups.filter((g) => opts.b_acl_override.includes(g))
    : [...opts.allowed_groups];
  const docType = inferDocType(opts.source_path);
  const docId = `DOC-${pseudoSha256(opts.filename, '').slice(0, 5).toUpperCase()}`;
  const repId = `rep-${pseudoSha256(opts.filename + opts.pii_policy, '').slice(0, 32)}`;
  const genId = `gen-${pseudoSha256(opts.filename + Date.now().toString(), '').slice(0, 8)}`;
  const protectedDigest = pseudoSha256(`${docId}|${opts.redacted_preview}|${opts.pii_policy}`);

  const aStages: StageTraceItem[] = [
    {
      id: '01',
      name: 'Receive',
      status: opts.signed_access_context ? 'pass' : 'fail',
      duration_ms: 8,
      summary: opts.signed_access_context
        ? `Signed access context verified; tenant=${opts.tenant_id.toLowerCase()}.`
        : 'Unsigned access context rejected at Stage 01.',
    },
    {
      id: '02',
      name: 'Identify',
      status: opts.signed_access_context ? 'pass' : 'skipped',
      duration_ms: 11,
      summary: `Format verified from bytes: ${opts.format.toUpperCase()} (${(opts.size_bytes / 1024).toFixed(1)} KB).`,
    },
    {
      id: '03',
      name: 'Scan (YARA-X)',
      status: !opts.signed_access_context
        ? 'skipped'
        : opts.contains_malware && opts.yara_scan_enabled
        ? 'fail'
        : !opts.yara_scan_enabled
        ? 'warn'
        : 'pass',
      duration_ms: 34,
      summary:
        opts.contains_malware && opts.yara_scan_enabled
          ? 'Blocked: VBA AutoOpen macro matched rules/starter.yar.'
          : opts.yara_scan_enabled
          ? 'Clean scan against starter.yar + PDF/DOCX risk checks.'
          : 'Scan disabled (prototype warning — required in production).',
    },
    {
      id: '04',
      name: 'Route',
      status: !opts.signed_access_context || (opts.contains_malware && opts.yara_scan_enabled) ? 'skipped' : 'pass',
      duration_ms: 4,
      summary: opts.needs_ocr
        ? `Routed to ${opts.format} parser + OCR fallback (${opts.ocr_enabled ? 'Tesseract enabled' : 'OCR disabled!'}).`
        : `Routed to deterministic ${opts.format.toUpperCase()} parser.`,
    },
    {
      id: '05',
      name: 'Extract',
      status: !opts.signed_access_context || (opts.contains_malware && opts.yara_scan_enabled)
        ? 'skipped'
        : opts.needs_ocr && !opts.ocr_enabled
        ? 'warn'
        : 'pass',
      duration_ms: opts.needs_ocr ? 148 : 42,
      summary:
        opts.needs_ocr && !opts.ocr_enabled
          ? 'Scanned PDF yielded zero text because OCR is disabled.'
          : 'Extracted pages, blocks, heading paths & source locators.',
    },
    {
      id: '06',
      name: `Protect (${opts.pii_policy})`,
      status: !opts.signed_access_context || (opts.contains_malware && opts.yara_scan_enabled)
        ? 'skipped'
        : opts.contains_secret && !opts.secret_scanner_enabled
        ? 'warn'
        : 'pass',
      duration_ms: 29,
      summary: `Masked ${opts.redaction_hits.length} sensitive entity/secret span(s) and re-scanned.`,
    },
    {
      id: '07',
      name: 'Assemble',
      status: !opts.signed_access_context || (opts.contains_malware && opts.yara_scan_enabled) ? 'skipped' : 'pass',
      duration_ms: 7,
      summary: `Built NormalizedDocument v1.0 + ${repId.slice(0, 14)}…`,
    },
    {
      id: '08',
      name: 'Deliver',
      status: !opts.signed_access_context || (opts.contains_malware && opts.yara_scan_enabled) ? 'fail' : 'pass',
      duration_ms: 5,
      summary:
        !opts.signed_access_context || (opts.contains_malware && opts.yara_scan_enabled)
          ? 'Emitted component-a.notice/1 (non-indexable).'
          : 'Emitted component-a.delivery/1 to Component B.',
    },
  ];

  // Determine stop conditions
  if (!opts.signed_access_context) {
    return {
      stream: 'notice',
      schema: 'component-a.notice/1',
      receipt_schema: null,
      outcome: 'rejected',
      error_code: 'A_ACCESS_CONTEXT_INVALID',
      effective_acl: [],
      doc_type: docType,
      document_id: docId,
      document_version: 'v1',
      generation_id: genId,
      representation_id: repId,
      protected_digest: protectedDigest,
      a_stages: aStages,
      b_stages: [],
      created_doc: null,
    };
  }

  if (opts.contains_malware && opts.yara_scan_enabled) {
    return {
      stream: 'notice',
      schema: 'component-a.notice/1',
      receipt_schema: null,
      outcome: 'quarantined',
      error_code: 'A_MALWARE_DETECTED',
      effective_acl: [],
      doc_type: docType,
      document_id: docId,
      document_version: 'v1',
      generation_id: genId,
      representation_id: repId,
      protected_digest: protectedDigest,
      a_stages: aStages,
      b_stages: [],
      created_doc: null,
    };
  }

  const aclMissing = effectiveAcl.length === 0;
  const bStages: StageTraceItem[] = [
    {
      id: 'M1',
      name: 'Enrich Metadata',
      status: aclMissing ? 'fail' : 'pass',
      duration_ms: 6,
      summary: aclMissing
        ? 'B_ACL_MISSING: Empty ACL intersection (deny-by-default quarantine).'
        : `doc_type=${docType}, trust=${opts.trust_level}, ACL=[${effectiveAcl.join(', ')}].`,
    },
    {
      id: 'M2',
      name: `Chunk (${opts.chunk_size} tok)`,
      status: aclMissing ? 'skipped' : 'pass',
      duration_ms: 14,
      summary: `Deterministic chunking (size=${opts.chunk_size}, overlap=${opts.chunk_overlap}) with ChunkOrigin map.`,
    },
    {
      id: 'M3',
      name: `Embed (${opts.embedding_model})`,
      status: aclMissing ? 'skipped' : 'pass',
      duration_ms: 52,
      summary: 'Computed vector embeddings (only ML step in Component B).',
    },
    {
      id: 'M4',
      name: 'Write STAGING',
      status: aclMissing ? 'skipped' : 'pass',
      duration_ms: 19,
      summary: 'Persisted document, parent_chunks, chunks & exact_digest into ParadeDB staging.',
    },
    {
      id: 'M5',
      name: 'Activate Generation',
      status: aclMissing ? 'skipped' : 'pass',
      duration_ms: 8,
      summary: `Atomic flip STAGING → ACTIVE; returned component-a.receipt/1.`,
    },
  ];

  if (aclMissing) {
    return {
      stream: 'delivery',
      schema: 'component-a.delivery/1',
      receipt_schema: 'component-a.receipt/1',
      outcome: 'quarantined',
      error_code: 'B_ACL_MISSING',
      effective_acl: [],
      doc_type: docType,
      document_id: docId,
      document_version: 'v1',
      generation_id: genId,
      representation_id: repId,
      protected_digest: protectedDigest,
      a_stages: aStages,
      b_stages: bStages,
      created_doc: null,
    };
  }

  const chunkId = `${docId.toLowerCase()}-v1-c01`;
  const exactDigest = pseudoSha256(opts.redacted_preview);
  const newDoc: KBDocument = {
    document_id: docId,
    title: opts.title,
    format: opts.format,
    document_version: 'v1',
    generation_id: genId,
    representation_id: repId,
    tenant_id: opts.tenant_id.toLowerCase(),
    state: 'ACTIVE',
    trust_level: opts.trust_level,
    doc_type: docType,
    owner_department: opts.owner_department,
    source_path: opts.source_path,
    effective_date: opts.effective_date,
    access_control: effectiveAcl,
    embedding_version: opts.embedding_model,
    policy_version: 'policy-2026.1',
    protected_digest: protectedDigest,
    pipeline_version: 'component-a/1.2.0',
    ocr_used: Boolean(opts.needs_ocr && opts.ocr_enabled),
    redaction_count: opts.redaction_hits.length,
    chunk_count: 1,
    parent_count: 1,
    ingested_at: new Date().toISOString(),
    chunks: [
      {
        chunk_id: chunkId,
        parent_id: `${docId.toLowerCase()}-v1-p01`,
        document_id: docId,
        document_version: 'v1',
        generation_id: genId,
        representation_id: repId,
        tenant_id: opts.tenant_id.toLowerCase(),
        chunk_type: opts.format === 'csv' ? 'table' : 'text',
        text: opts.redacted_preview,
        page_start: opts.format === 'pdf' || opts.format === 'docx' ? 1 : null,
        page_end: opts.format === 'pdf' || opts.format === 'docx' ? 1 : null,
        char_start: 0,
        char_end: opts.redacted_preview.length,
        section_path: [opts.owner_department, opts.title],
        exact_digest: exactDigest,
        protected_digest: protectedDigest,
        trust_level: opts.trust_level,
        doc_type: docType,
        access_control: effectiveAcl,
        effective_date: opts.effective_date,
        embedding_version: opts.embedding_model,
        token_count: Math.max(12, Math.ceil(opts.redacted_preview.length / 4)),
        vector_3d: [
          Number(((Math.sin(docId.charCodeAt(4)) * 1.4)).toFixed(2)),
          Number(((Math.cos(docId.charCodeAt(5)) * 1.2)).toFixed(2)),
          Number((((effectiveAcl.length % 3) - 1) * 0.9).toFixed(2)),
        ],
        origin_segments: [
          {
            kind: opts.format === 'csv' ? 'cell' : 'text',
            chunk_start: 0,
            chunk_end: opts.redacted_preview.length,
            block_id: 'p1-b1',
            page_index: opts.format === 'pdf' || opts.format === 'docx' ? 0 : null,
            page_number: opts.format === 'pdf' || opts.format === 'docx' ? 1 : null,
            block_start: 0,
            block_end: opts.redacted_preview.length,
            locator:
              opts.format === 'csv'
                ? { kind: 'rows', start: 1, end: 1 }
                : opts.format === 'html'
                ? { kind: 'html_element', ref: 'main > p:first-child' }
                : opts.format === 'txt'
                ? { kind: 'lines', start: 1, end: 3 }
                : { kind: 'page', start: 1, end: 1 },
          },
        ],
      },
    ],
  };

  return {
    stream: 'delivery',
    schema: 'component-a.delivery/1',
    receipt_schema: 'component-a.receipt/1',
    outcome: 'activated',
    error_code: null,
    effective_acl: effectiveAcl,
    doc_type: docType,
    document_id: docId,
    document_version: 'v1',
    generation_id: genId,
    representation_id: repId,
    protected_digest: protectedDigest,
    a_stages: aStages,
    b_stages: bStages,
    created_doc: newDoc,
  };
}
