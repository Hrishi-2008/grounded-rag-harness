# Component A: document ingestion and extraction

Component A turns uploaded PDF, DOCX, TXT, CSV and HTML files into validated, redacted
`NormalizedDocument` records (contract v1.0) for Component B. This folder holds all of A's code.

Status: **v1.2, all five phases, the integration handoff and the pre-merge changes done** (pipeline
`component-a/1.2.0`, redaction policy `redact-v2`). The NormalizedDocument contract is still v1.0, unchanged. All 20 test-plan scenarios pass end to end; see
`reports/test_report.md`.

- Phase 1: the settings, the contract models, four synthetic samples, the exported JSON Schema, contract
  tests and the setup check.
- Phase 2: stages 01 Receive and 02 Identify: the signed access-context check, the size-limited read,
  format and structure checks, the content hash, the SQLite version tracker, an outcome record for every
  stopped job, and one structured log line per stage.
- Phase 3: stages 04 Route and 05 Extract: one parser per format, returning pages, blocks with heading
  paths, tables and real locations.
- Phase 4: stages 03 Scan, 06 Protect, 07 Assemble and 08 Deliver, so `ingest()` runs all eight stages
  and returns a finished record.
- Phase 5: OCR for scanned PDF pages, mixed-page warnings, automatic retries, all 20 scenarios in one
  run, and the test report.
- Integration (v1.1): the work the team's integration audit gave A. A representation descriptor for each
  release, a Delivery stream B indexes and a separate notice stream it never indexes, B's receipts,
  exact table row numbers, real PDF page labels, merged-cell flags and a schema-only bundle for B.
  See "Integration handoff" below.
- Pre-merge (v1.2): the lead's pre-merge spec for A (A-01 to A-03) and two masking fixes from a team review.
  Tenant IDs are lowercased (`acme`); allowed groups are checked against the agreed format (bare names for
  now, `group:` names once decided); Python 3.12 is supported; written-out secrets ("password is abc123")
  and names in table headings and name columns are masked. See "Pre-merge changes (v1.2)" below.

## Layout

```text
component_a/
  app/
    config.py               settings from COMPONENT_A_ environment variables (pydantic-settings)
    pipeline.py             ingest(): runs the eight stages in order and stops a job at the first problem
    handoff.py              handoff(): a Delivery for B's index or an IntakeNotice; redeliver(); acknowledge()
    parsers/
      base.py               ParseResult: pages, tables, title, warnings and page errors
      pdf_parser.py         pdfplumber: text per page, headings from font size, ruled tables
      ocr.py                pypdfium2 + Tesseract: scanned pages, and the mixed-page check
      docx_parser.py        python-docx: heading styles, lists, tables, paragraph positions
      txt_parser.py         paragraphs, headings and line ranges
      csv_parser.py         one table; row numbers count records from the header
      html_parser.py        Beautiful Soup: sections, element refs; scripts and frames removed
    processing/
      tables.py             heading paths, table cleanup and "Header: value" table blocks
      normalizer.py         Unicode NFC, control characters, invisible break marks, broken lines, spacing
      provenance.py         which extractors and policy versions produced a record
      release.py            the representation descriptor made for each released record
    security/
      malware_scanner.py    stage 03: YARA-X rules plus PDF and DOCX risk checks, with a time limit
      secret_scanner.py     passwords, keys, tokens and connection strings
      pii_detector.py       Presidio with spaCy: names, emails, phones, Indian and US IDs (no network)
      redactor.py           stage 06: masks text, titles, heading paths and table cells, then re-scans
    ingestion/
      receiver.py           signed access-context check and the size-limited read
      validator.py          format from the bytes; damaged, encrypted and unsupported files
      version_tracker.py    document IDs, versions, attempts, records, representations and receipts, in SQLite
    schemas/
      input.py              IngestionRequest
      output.py             NormalizedDocument v1.0 and the release check
      companion.py          companion records v1: Representation, Delivery, IntakeNotice, Receipt
      errors.py             the 16 error codes, warning codes, OutcomeRecord, IngestionError
      examples.py           the four synthetic samples
    utils/
      hashing.py            sha256 over the original bytes
      logger.py             one JSON log line per stage: codes, IDs, counts and timings only
  rules/
    starter.yar             YARA-X rules used by stage 03 (add a test file with every new rule)
  reports/
    test_report.md          results of the 20 scenarios and the risky files (generated)
  contracts/
    schema/                 JSON Schema files for B (generated, do not edit by hand)
    samples/                completed.json, redacted.json, partial.json, failed.json (generated)
    pipeline/               seven records produced by the real pipeline from synthetic files (generated)
    handoff/                deliveries, notices and a receipt from the real pipeline (generated)
    a_contract.py           standard-library-only digest and binding checks, for B, D and E
  scripts/
    export_contracts.py     regenerates contracts/schema and contracts/samples from the code
    export_pipeline_records.py  regenerates contracts/pipeline by running the pipeline
    export_handoff_records.py   regenerates contracts/handoff by running the pipeline and handoff()
    setup_check.py          checks a machine is ready
    demo_intake.py          runs synthetic uploads through intake and prints each result
    demo_extract.py         runs one synthetic file per format through extraction and prints the blocks
    demo_pipeline.py        runs all eight stages: masking, quarantine and a held partial record
    demo_ocr.py             scanned, blank, damaged and mixed PDF pages through all eight stages
    demo_handoff.py         what B indexes and what it only hears about: duplicates, reprocessing, receipts
    run_scenarios.py        runs the 20 scenarios, the risky files and pytest; writes reports/test_report.md
    trace_passage.py        A's side of the joint check with B and D: where one passage came from
  tests/
    fixtures/synthetic.py   synthetic files and signed requests, built in code
    scenarios.py            the 20 test-plan scenarios and the risky files, defined once
    contract/               the files B uses are valid and up to date
    unit/                   every contract guarantee, intake, parser, OCR, risk-check and masking rule
    integration/            the scenarios and the whole pipeline through ingest()
  requirements.txt          pinned versions (Python 3.11 or 3.12)
```

## Setup

Baseline: **Python 3.11 or 3.12** and **Tesseract 5 with English data**. The commands below use 3.11;
with 3.12, write `python3.12` (or `py -3.12`) instead.

macOS (Homebrew):

```bash
brew install python@3.11 tesseract
```

Mac notes:

- Use macOS 15 or newer (the versions Homebrew supports). Apple Silicon works with the pins as they are.
- Intel Macs: change `presidio_analyzer` and `presidio_anonymizer` to `2.2.364` in `requirements.txt`.
  The pinned 2.2.366 needs cryptography 50, which has no Intel Mac build.
- If Conda is installed, run `conda deactivate` before creating or activating `.venv`, so Conda's
  `(base)` environment does not mix with this one.

Ubuntu or Debian:

```bash
sudo apt install python3.11 python3.11-venv tesseract-ocr tesseract-ocr-eng
```

Windows: install Python 3.11 from python.org and Tesseract from the UB Mannheim installer, add
Tesseract to PATH, then use `py -3.11 -m venv .venv` and `.venv\Scripts\activate` below.

Then, from this folder:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt        # includes the spaCy model en_core_web_lg (about 400 MB)
cp .env.example .env                   # local settings; never commit .env
python -m scripts.setup_check          # must end with READY
pytest                                 # must pass
```

The setup check confirms Python 3.11 or 3.12, Tesseract with English data, the spaCy model, and that
"Paid leave is 20 days per year." is read back from a synthetic scanned page.

Tested setups, with identical Python package versions on both:

- Linux: Python 3.11.18, Tesseract 5.3.4, spaCy 3.8.21 with en_core_web_lg 3.8.0
- Linux: Python 3.12.3 with the same pins: the full test suite passes
- macOS 15.6.1 on Apple Silicon: Python 3.11.18 and Tesseract 5.5.6 from Homebrew

## Intake (stages 01 and 02)

`app.pipeline.ingest(file, request, settings, tracker)` checks the signed access context before reading a
byte, reads at most `max_file_size_mb`, decides the format from the content, checks that no PDF page is
too large to render (`max_render_pixels`), hashes the original bytes and decides `new`, `revision`,
`reprocess` or `duplicate`. A job that stops returns an `OutcomeRecord`, which is also stored in the
tracker; it never reaches B. To see it run:

```bash
python -m scripts.demo_intake
```

Known limits in v1.0: text files must be UTF-8; a CSV needs the same number of cells in every row. A DOCX
is only listed in stage 01; the DOCX parser checks the unpacked size (`max_unzipped_size_mb`) before it
unpacks anything, and from Phase 4 the stage 03 risk checks run first.

## Extraction (stages 04 and 05)

Stage 04 picks the parser from the type detected in stage 01. Stage 05 returns, for every format, pages
in order, blocks (heading, paragraph, list or table) each with its `heading_path` and block ID, tables
with headers and rows, and a real location. To see it run:

```bash
python -m scripts.demo_extract
```

| Format | One entry in `pages[]` per | Located by |
| --- | --- | --- |
| PDF | physical page | `page`, with the real `page_number` |
| DOCX | top-level section (highest heading level used) | `paragraphs`: body paragraphs and tables counted from 1 |
| TXT | top-level section, or a window of `txt_window_lines` lines | `lines`, counted from 1 |
| CSV | the whole file (one table) | `rows`: records counted from 1, header = row 1 |
| HTML | top-level section | `html_element`: `#id`, or an XPath such as `/html[1]/body[1]/p[2]` |

Tables are kept twice: structured in `tables[]`, and as table blocks whose text keeps each value with
its header (`Employee level: Intern | Annual leave: 10 days`), split every `table_rows_per_block` rows.
Links to outside content add an `EXTERNAL_LINK` warning; the linked content is never fetched.

Known limits in v1.0: PDF tables are found from ruling lines; multi-column PDF layouts may interleave;
DOCX headers, footers, footnotes and text boxes are not read; TXT headings are Markdown (`## Title`),
numbered (`4.2 Leave Policy`) or a first-line title.

## OCR (part of stage 05)

A PDF page with no usable text layer (a scan, text that cannot be decoded, or a page the PDF parser could
not read) is drawn with pypdfium2 at `ocr_dpi` (300) and read with Tesseract (`ocr_languages`). To see it
run:

```bash
python -m scripts.demo_ocr
```

| What OCR finds | Page status | Record |
| --- | --- | --- |
| Words | `ok`, `extraction_method` `ocr` | One paragraph block per paragraph; `LOW_OCR_CONFIDENCE` when the mean word confidence is under `ocr_min_confidence` (60) |
| No words, no ink | `blank` | Nothing is missing |
| No words, but ink on the page | `failed` | `OCR_FAILED` for that page; the document is partial, or `OCR_FAILED` for the job when no page is usable |
| A page with text and an image whose text adds `mixed_page_min_extra_words` (3) or more words | `ok`, `extraction_method` `mixed` | Native text kept once; `IMAGE_TEXT_MAY_BE_MISSING`; the document is partial |

A page whose OCR takes longer than `ocr_timeout_per_page_seconds` is tried again, up to `max_attempts`.
A missing Tesseract or language pack stops the job with `POLICY_UNAVAILABLE`, since it is a setup problem.
OCR text is masked in stage 06 like any other text.

Known limits in v1.0: OCR reads whole pages (region-level OCR comes in v1.1); scanned pages give
paragraphs only, without headings or tables; OCR can misread characters, numbers included.

## Scan (stage 03)

Before any parser opens a file, stage 03 runs the YARA-X rules in `yara_rules_dir` over the original
bytes, and checks PDFs for JavaScript, launch actions and attached files, and DOCX files for macros,
embedded objects and ZIP bombs. Any finding quarantines the job with `SECURITY_BLOCKED`. If the checks
take longer than `scanner_timeout_seconds` or break, they run again, up to `max_attempts` (3) in all, and
then the job stops with `SCAN_FAILED` (retryable); a check that did not finish is never treated as clean. Missing or broken rules stop the job with
`POLICY_UNAVAILABLE`. A clean scan only means no rule matched; it is not proof that a file is safe.

## Protect, assemble and deliver (stages 06 to 08)

Stage 06 normalizes the text first (NFC, control characters, invisible break marks such as soft hyphens
and zero-width spaces, broken lines), then masks personal data and
secrets with labels such as `[PERSON]`, `[EMAIL]`, `[PHONE]`, `[GOV_ID]` and `[SECRET]`, in block text,
page text, titles, heading paths and table cells. It then scans the masked record again for emails,
phones, IDs and secrets. Anything still found stops the job with `REDACTION_FAILED`, and nothing is
released. Names are not part of that second scan: the name model, run again over masked text, flags
ordinary words as names. `redaction_summary` holds only counts per label. To see it run:

```bash
python -m scripts.demo_pipeline
```

Decisions in v1.0:

- Personal data is masked, never refused: the record keeps the facts and loses the values.
- When findings overlap, the whole span is masked under the most specific label: a secret first, then an
  email, phone or ID, then a name.
- Findings that Presidio scores under `pii_min_score` (0.3) are ignored, and Presidio's catch-all PAN
  pattern is left out: it matched any ten-character code, such as the date 2026-12-23.
- Long text is read in windows of 100,000 characters that overlap, so no text is too long to mask.
- Masking that breaks for any reason stops the job with `REDACTION_FAILED`.
- Table headers are checked for secrets, emails, phones and IDs, and for names only when the finding is
  a full name of two or more capitalised words, so "Priya Raman" is masked while "Token" or "Manager"
  stays readable. Cells are checked with their row as context, and in a column whose header says it holds
  names ("Name", "Employee name", "Approved by" ...) every non-empty cell is masked as `[PERSON]` (v1.2).
- Secrets written out in a sentence ("the password is abc123", "API key was 'sk-1234'") are masked when
  the value has at least 4 characters with a digit or symbol, so "the password is reset every 90 days"
  stays intact (v1.2).
- Presidio runs fully offline: the spaCy model is installed with the requirements, and no address
  list is downloaded at run time. Component A makes no network calls.
- Stage 07 builds the record and validates it against contract v1.0; any violation stops the job with
  `SCHEMA_INVALID`.
- Stage 08 releases a `completed` record to B. A `partial` record (some pages failed) is kept in A as a
  `HeldRecord` unless `allow_partial_delivery` is on. Every assembled record is stored in the tracker,
  with whether it was released.

Known limits: addresses are not detected yet; names are found by the spaCy model and can be
missed, especially single first names; the starter rules are a starting point, not a full antivirus.

## Pre-merge changes (v1.2)

From the lead's `docs/pre_merge/COMPONENT_A_PRE_MERGE_IMPLEMENTATION_SPEC.md`, plus two fixes from a team
review. NormalizedDocument 1.0 and every schema in `contracts/schema/` are unchanged.

| Item | What changed |
|---|---|
| A-01 principals (OD-01) | After the signature check, `allowed_groups` must be a non-empty list in the agreed format. `principal_format` = `bare` (default: plain names, B adds `group:` once, as B's adapter does today) or `canonical` (every entry is `group:<name>`, as B's search side expects). `user:` and `role:` never belong in `allowed_groups`. An empty list is `MISSING_ACCESS_CONTEXT`; any other format is `UNVERIFIED_ACCESS_CONTEXT`. When OD-01 is decided, change the setting; no code change. |
| A-02 Python (OD-04) | `requires-python = ">=3.11,<3.13"`. The full test suite passes on 3.11.18 and 3.12.3 with the pinned packages, including yara-x and spaCy. |
| A-03 tenant IDs (OD-02) | `tenant_id_case` = `lower` (default): after the signature check the tenant ID is trimmed and lowercased, so `ACME` and `acme` are one tenant everywhere; it must then match `^[a-z0-9][a-z0-9._-]{0,63}$`. `exact` keeps it as signed. Samples, fixtures and `contracts/` now use `acme`. |
| Secrets | "password is abc123", "pwd was Xy7#k2", "API key is 'sk-1234'" are masked; ordinary sentences about passwords are not. |
| Names in tables | Full names in table headings, and every cell of a names column, are masked as `[PERSON]`. |
| Policy version | `redaction_policy_version` is `redact-v2`, so every document already processed is processed again on its next upload and released as a new generation that replaces the old one in B. |

Not in this version, by decision: binding the file's hash into the signed context (the trusted upload
service has to send it first, so it waits for the lead), and reading DOCX headers and footers (new kinds
of blocks for B, so after the base model).

## Integration handoff (v1.1)

This answers the team's integration audit for A (`reports/COMPONENT_A_INTEGRATION_REMEDIATION.md` in
the audit). NormalizedDocument stays v1.0 because B's reader rejects extra keys; everything new is in
separate companion records with their own `schema_version` (`app/schemas/companion.py`).

```python
from app.handoff import acknowledge, handoff, redeliver

result = ingest(file, request, settings, tracker)
item = handoff(result, tracker)       # a Delivery (index it) or an IntakeNotice (never index it)
```

To see it run: `python -m scripts.demo_handoff`.

**Representation descriptor.** Each release gets a new `Representation`: `representation_id` (unique for
every release), `generation` (1, 2, 3 ... for the document), `representation_action` (new, revision or
reprocess), `supersedes`, tenant, document, version and `ingestion_id`, `content_hash` (the original
bytes), `protected_digest` (the released record), `access_digest` (the signed access context),
`policy_version`, `extractor_version`, `lineage_ref`, `processing_status`, `warning_codes` and
`merged_cell_tables`. The trace ID is never used as identity.

**Duplicate or reprocess.** A version is reused only when the bytes, both policy versions, the pipeline
version and the signed access context all match; then the upload is a duplicate, and its notice names
the representation already delivered (`existing_representation_id`). If any of them changed (a new
redaction policy, or a narrower group list), the same version is processed again and released as a new
generation that supersedes the old one. Different tenants with the same `source_ref` are separate
documents.

**Delivery eligibility.** A `Delivery` is the only thing B indexes. It is built from what the tracker
stored, only for a released record, and building it checks again that the descriptor matches the
document, the security check passed, protection finished, and each page's text is its blocks joined by
one blank line. Held, duplicate, rejected, quarantined and failed jobs become an `IntakeNotice` with
safe IDs and codes only, `indexable: false`. A partial record is delivered only when
`allow_partial_delivery` is on, with `failed_pages`, `errors` and `warnings` kept.

**Access context.** A copies the signed `access_context` unchanged; the signature (HMAC over tenant,
source and access context) is checked before the file is read, so the grant source is authenticated.
`allowed_groups` holds group names in the format set by `principal_format` (see "Pre-merge changes (v1.2)"):
today bare names exactly as the trusted service signed them (for example `all-employees`), and B adds its
`group:` prefix once. A does not decide indexing rights
or classification: `visibility` is passed through as signed and confers neither.

**Receipts and recovery.** B answers each Delivery with a `Receipt` (`activated`, `duplicate`,
`rejected` or `failed`), recorded with `acknowledge()`. A timeout is just a missing receipt:
`tracker.awaiting_receipt()` lists current representations without a good receipt, and `redeliver()`
sends the same Delivery again, byte for byte. Neither ever ingests again or turns a released record into
a failure. A superseded representation is never sent again. A's own retries (risk checks, OCR pages)
stay inside the job and are limited by `max_attempts`.

**Coordinates.**

- PDF `page_number` is the physical page. `page_label` is the PDF's own label (such as "iv") and null
  when the file defines none; it is never a copy of the page number.
- Table `rows[i]` is always data row i + 1 of the original table: blank rows inside the data are kept as
  empty cells, and only blank rows before or after the data are dropped. For CSV, `rows[i]` is record
  `location.start + i` of the file (records count from 1 and include the header).
- Tables with merged cells are named in `merged_cell_tables`: DOCX repeats a merged value in each cell it
  spans, PDF leaves the spanned cell blank, and HTML does not expand `colspan` or `rowspan`.
- An image that may hold text is `IMAGE_TEXT_MAY_BE_MISSING` on its page. Low OCR confidence is
  `LOW_OCR_CONFIDENCE` with a fixed message; no score is sent. Footnotes, headers and text boxes are not
  read in this version.

**Schema-only bundle.** `contracts/schema/` holds JSON Schemas for every record, and
`contracts/a_contract.py` does the digest and binding checks with the standard library only, plus
`compare()` (first, duplicate, newer or stale). Other components can validate A's records without
importing A's code or its scanners. Examples from the real pipeline are in `contracts/handoff/`.

## Testing and the test report

```bash
pytest                              # every test, under a minute
python -m scripts.run_scenarios     # the 20 scenarios, the risky files and pytest; writes the report
```

`tests/scenarios.py` defines each scenario once; pytest and the report run the same checks. The report
lists results, known gaps, deferred work and the Definition of Done, in codes and counts only.

## Adding a format

1. Agree it with B and D first: a new `source_type` changes the contract and raises `schema_version`.
2. Add the type to `SourceType` in `app/schemas/output.py` and to `allowed_types` in `app/config.py`.
3. Detect it from its bytes in `app/ingestion/validator.py`, with distinct codes for damaged, encrypted
   and unsupported files.
4. If it is a container (a ZIP, an Office file), add its risky parts to `app/security/malware_scanner.py`.
5. Write `app/parsers/<format>_parser.py` returning a `ParseResult` with real locations, and register it
   in `PARSERS` in `app/parsers/__init__.py`.
6. Add synthetic files to `tests/fixtures/synthetic.py`, parser tests, and a scenario in
   `tests/scenarios.py`; then run `python -m scripts.export_contracts`, `pytest` and
   `python -m scripts.run_scenarios`.

## Working on the contract

- The models in `app/schemas/` are the contract. Any change raises `schema_version` and is agreed
  with B and D first.
- After changing a model or a sample, run `python -m scripts.export_contracts` and commit the
  regenerated `contracts/` files. The contract tests fail if they are stale.
- Never put real documents, real personal data or real secrets in samples or tests.

## Git workflow

All of Component A's work is in `component_a/` on one branch, `Component-A`, named like the other
components' branches (`Component-D`, `Component-E`). It was called `component-a` up to v1.1. Work ends
with a pull request from `Component-A` into `main`.

```bash
git checkout Component-A        # the first time: git checkout -b Component-A
git pull origin main            # bring in main's latest changes, including merged pull requests
# ...work, then from the repository root:
git add component_a
git commit -m "Component A: what the change delivers"
git push -u origin Component-A
```

Open the pull request on GitHub (base `main`, compare `Component-A`), describe what it delivers and how
it was tested, and ask B to review any change to the contract files.

## What B receives

- Phase 1: `contracts/samples/*.json` and `contracts/schema/*.json`. B validates against the schema or
  imports `app.schemas.NormalizedDocument` directly. A `failed.json`-style outcome record never reaches
  B; it shows what A keeps for jobs that stop.
- Phase 4: `contracts/pipeline/*.json`, one record per format plus one with masked personal data, all
  produced by `ingest()`. B can test chunking against exactly what A sends. The contract is unchanged.
  `ingest()` returns a `NormalizedDocument` only when the record may go to B; a `HeldRecord` or an
  `OutcomeRecord` stays in A.
- Phase 5: `contracts/pipeline/scanned_pdf.json`, a page read with OCR (`extraction_method` `ocr`), and
  `reports/test_report.md`. For the joint check with B and D, `python -m scripts.trace_passage` prints
  where a passage in one of these records came from.
- Integration (v1.1): `contracts/handoff/` (deliveries, notices, a receipt), the companion schemas in
  `contracts/schema/`, and `contracts/a_contract.py`. The v1.0 schema files are unchanged. Regenerate
  with `python -m scripts.export_contracts`, `python -m scripts.export_pipeline_records` and
  `python -m scripts.export_handoff_records`.
