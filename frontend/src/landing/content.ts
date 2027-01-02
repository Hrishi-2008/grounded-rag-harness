/**
 * Editable copy for the Grounded RAG Harness landing page (/).
 * Team owner names are NOT duplicated here — they come directly from `src/config/owners.ts`.
 */

export const FOOTER_CREDIT = 'Built by the project team';

export const NAV_LINKS = [
  { href: '#how-it-works', label: 'How it works' },
  { href: '#use-cases', label: 'Use cases' },
  { href: '#features', label: 'Features' },
  { href: '#architecture', label: 'Architecture' },
  { href: '#team', label: 'Team' },
  { href: '#faq', label: 'FAQ' },
];

export const HERO_COPY = {
  headlineAccent: 'Evidence-first',
  headlineLine2: 'answers from',
  headlineLine3: 'your documents',
  body: "Grounded RAG Harness answers only from documents each person is allowed to see, cites every claim, and says plainly when the evidence isn't there.",
  primaryCta: 'Open the harness',
  secondaryCta: 'View architecture',
  trustItems: [
    'Permission-aware retrieval',
    'Every claim cited',
    'Abstains when unsure',
  ],
  badgeText: 'Evidence first. Deterministic first.',
  consoleTitle: 'Leave policy question',
  consoleStatuses: ['Retrieving', 'Checking evidence', 'Verifying', 'Verified'],
  answerChipDoc: 'Leave Policy v2, p.4',
  answerChipStatus: 'Verified',
  answerMainText: 'Full-time employees receive 22 days of paid annual leave per calendar year, with up to 5 days rolling over to Q1.',
  answerFadedText: 'Approval timeline: not found in the documents you can access.',
  answerFadedChip: 'Partial answer',
  cornerTiles: [
    { id: 'A', label: 'Ingest and protect' },
    { id: 'B', label: 'Index with permissions' },
    { id: 'C', label: 'Retrieve' },
    { id: 'D', label: 'Assess evidence' },
  ],
  stripLine: 'Five components, one evidence-first pipeline.',
  stripLink: 'See the architecture',
  stripItems: [
    { id: 'ingestion', label: 'Ingestion' },
    { id: 'indexing', label: 'Indexing' },
    { id: 'retrieval', label: 'Retrieval' },
    { id: 'evidence', label: 'Evidence' },
    { id: 'controller', label: 'Controller' },
  ],
};

export const FACTS_STRIP = [
  { value: 5, label: 'Components', detail: 'A through E' },
  { value: 8, label: 'Assessment stages', detail: 'Deterministic D checks' },
  { value: 5, label: 'Release checks', detail: 'Fail-closed E gate' },
  { value: 6, label: 'Dashboard pages', detail: 'Interactive /app views' },
];

export const GROUNDED_DEMO_COPY = {
  eyebrow: 'Grounded by design · Sample data',
  title: 'Every sentence tied to a verified document span.',
  lead: 'Rather than trusting a single monolithic prompt, Grounded RAG Harness separates ingestion, permission-enforced storage, hybrid retrieval, evidence checking, and final release verification into independent components.',
  answerLabel: 'Sample answer',
  answerPrefix: 'Full-time employees receive ',
  answerHighlight: '22 days of paid annual leave per calendar year, with up to 5 days rolling over to Q1',
  answerSuffix: '. Carry-over applies automatically.',
  sourceLabel: 'Authorized source snippet',
  sourcePrefix: 'Section 3.1 Annual Leave — ',
  sourceHighlight: '22 days of paid annual leave per calendar year, with up to 5 days rolling over to Q1',
  sourceSuffix: '. Carry-over requests expire on March 31.',
  sourceChips: ['DOC001 v2', 'p.4', 'digest verified'],
  pairHint: 'Hover or focus either highlight to inspect the linked span.',
  pairedLabel: 'Exact span match · UTF-8 digest verified',
};

export const HOW_IT_WORKS_STEPS = [
  {
    num: '01',
    title: 'Ingest and protect',
    desc: 'Scan files, extract clean text, and redact sensitive fields before anything enters the index.',
  },
  {
    num: '02',
    title: 'Index with permissions',
    desc: 'Chunk documents with exact offsets and store tenant and group ACLs alongside every vector.',
  },
  {
    num: '03',
    title: 'Retrieve only what you may see',
    desc: 'Run hybrid keyword and vector search with mandatory permission filtering before top-k ranking.',
  },
  {
    num: '04',
    title: 'Assess the evidence',
    desc: 'Check authority, version conflicts, and requirement coverage across eight deterministic stages.',
  },
  {
    num: '05',
    title: 'Generate, verify and cite',
    desc: 'Validate every digest, offset, and grant fail-closed, or abstain cleanly when proof is missing.',
  },
];

export const USE_CASES = [
  {
    id: 'hr',
    tabLabel: 'HR',
    title: 'HR policies',
    question: 'How many annual leave days roll over to Q1?',
    principals: ['tenant:acme', 'group:staff', 'group:hr'],
    requiredAccess: 'Allowed for caller (group:hr)',
    outcomeStatus: 'VERIFIED',
    outcomeTone: 'emerald' as const,
    outcomeSummary: 'Full-time employees receive 22 days of paid annual leave per calendar year, with up to 5 days rolling over to Q1.',
    outcomeMeta: 'DOC001 v2 · p.4 · 5/5 release checks passed',
    illustration: 'query-empty' as const,
  },
  {
    id: 'finance',
    tabLabel: 'Finance',
    title: 'Finance documents',
    question: 'What is the approved Q4 travel reimbursement ceiling and exception approval timeline?',
    principals: ['tenant:acme', 'group:finance'],
    requiredAccess: 'Allowed for caller (group:finance)',
    outcomeStatus: 'PARTIAL',
    outcomeTone: 'amber' as const,
    outcomeSummary: 'Q4 travel ceiling is $2,500 per trip (Finance Policy v3, §4.2). Exception approval timeline is not present in authorized documents and is marked unverified.',
    outcomeMeta: 'FIN004 v3 · §4.2 · 1 unsupported sub-claim withheld',
    illustration: 'abstain' as const,
  },
  {
    id: 'engineering',
    tabLabel: 'Engineering',
    title: 'Engineering handbooks',
    question: 'Which readiness checks run before shifting production traffic?',
    principals: ['tenant:acme', 'group:hr'],
    requiredAccess: 'Requires group:engineering',
    outcomeStatus: 'DENIED',
    outcomeTone: 'rose' as const,
    outcomeSummary: 'Blocked inside retrieval before top-k ranking: caller lacks group:engineering. Zero engineering chunks entered evidence assessment or answer generation.',
    outcomeMeta: '0 chunks visible · fail-closed ACL isolation',
    illustration: 'acl-denied' as const,
  },
];

export const FEATURES = [
  {
    title: 'Permission-aware retrieval',
    desc: 'Tenant and principal filters run inside search before ranking — empty ACL means visible to nobody.',
  },
  {
    title: 'Cited answers',
    desc: 'Every supported claim links directly to its document version, chunk ID, and exact Unicode code-point span.',
  },
  {
    title: 'Reliable abstention',
    desc: 'When authorized documents do not support a question, the harness stops cleanly instead of guessing.',
  },
  {
    title: 'Conflict detection across document versions',
    desc: 'Surfaces contradictions between approved policies and unratified drafts using an explicit authority hierarchy.',
  },
  {
    title: 'Bounded retries',
    desc: 'Component E caps attempts, deadlines, and budgets so no query loops indefinitely.',
  },
  {
    title: 'Audit trail without text leakage',
    desc: 'Logs record operation metadata, scope hashes, and drop counts — never raw query or document text.',
  },
];

export const FAIL_CLOSED_CHECKS = [
  { name: 'digest', detail: 'Exact UTF-8 SHA-256 matches stored chunk text', status: 'PASS' },
  { name: 'offsets', detail: 'Chunk-relative Unicode code-point bounds valid', status: 'PASS' },
  { name: 'representation', detail: 'representation_id matches live source version', status: 'PASS' },
  { name: 'attempt', detail: '1-based E attempt aligns with 0-based D snapshot', status: 'PASS' },
  { name: 'access grant', detail: 'Tenant and principal grant active at commit time', status: 'PASS' },
];

export const ARCHITECTURE_BOXES = [
  { id: 'A', name: 'Component A', role: 'Intake, malware scan, OCR & PII redaction', lane: 'offline' },
  { id: 'B', name: 'Component B', role: 'Chunk origins, vectors & SQL ACL search', lane: 'offline' },
  { id: 'C', name: 'Component C', role: 'Query normalization, hybrid search & RRF', lane: 'online' },
  { id: 'D', name: 'Component D', role: '8-stage rerank, conflicts & SupportMap', lane: 'online' },
  { id: 'E', name: 'Component E', role: 'Budgets, fail-closed gate & receipts', lane: 'online' },
];

export const FAQ_ITEMS = [
  {
    q: 'How is this different from a normal chatbot?',
    a: 'A normal chatbot answers from memorized model weights or loosely retrieved snippets. Grounded RAG Harness enforces permission filtering before ranking, separates five clear component boundaries, and checks every claim against stored citations before anything is shown.',
  },
  {
    q: "What happens when the documents don't contain the answer?",
    a: 'It abstains or marks the unverified part clearly instead of filling the gap. If no authorized chunk supports the question, the release gate blocks publication cleanly.',
  },
  {
    q: "Can it show someone documents they shouldn't see?",
    a: 'Permissions are enforced inside retrieval before top-k ranking, and identity comes from a trusted platform object rather than the query text. Empty ACLs deny everyone. Even so, no system can promise zero bugs without independent security testing.',
  },
  {
    q: 'Does it make things up?',
    a: 'The pipeline is designed to be deterministic-first: every published statement must map to a verified span, digest, and active access grant. That sharply reduces unsupported claims, though no software system can guarantee zero errors.',
  },
  {
    q: 'Is this production-ready?',
    a: 'No — it is a student team project. Every claim is checked against evidence, but no system can promise zero errors; this demo runs on sample data and real uploads are disabled pending security review.',
  },
];

export const CLOSING_COPY = {
  title: 'Ready to inspect the pipeline?',
  subtitle: 'Explore the interactive dashboard, switch identity scopes, and test the fail-closed release gate yourself.',
  primaryCta: 'Open the harness',
  secondaryCta: 'View architecture',
};
