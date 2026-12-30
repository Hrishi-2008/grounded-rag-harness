# Grounded RAG Harness — Frontend Prototype

Interactive **React + TypeScript + Three.js** workbench prototype for the five-component Grounded RAG Harness (`main` `06c0f1d`).

> **Note:** This is a standalone frontend prototype wired to deterministic, contract-accurate simulated execution (no PostgreSQL, API keys, or backend server required).

## Features
- **3D Topology Overview** — Interactive Three.js WebGL architecture flow (`A → B` offline intake and `E → C ⇄ B → D → E` online runtime) plus a live **3D Vector Space** projection reflecting ACL/tenant visibility.
- **Query Harness Console** — Full controls for Component C (`hybrid`/`keyword`, `rrf_k`, weights, refinement rungs 1–2), Component D (`as_of`, reranker, verifier, token budget), and Component E (`provider_route`, `entailment_mode`, budgets, fail-closed gate) with inline chunk-relative citation highlighting and copyable wire JSON.
- **Ingestion & Protection Studio** — File drop / presets through Component A (stages 01–08, YARA-X, OCR, `redact-v2` diff) and Component B (stages M1–M5, live `A ∩ B` ACL narrowing quarantine check).
- **Corpus, ACL & Lifecycle** — Filterable document table, live ACL mutation, lifecycle transitions (`ACTIVE`/`SUPERSEDED`/`DELETED`), `ChunkOrigin` segment maps, and 3D embedding view.
- **Evidence & Fail-Closed Gates** — Interactive tamper simulator verifying `STALE_REPRESENTATION`, `INVALID_OFFSET`, `INVALID_RETRIEVAL`, and `SOURCE_UNAVAILABLE` rejection gates.
- **Contracts, Errors & Telemetry** — Shared wire schema catalog, error codes, latency breakdown, security audit stream, and Reduced Motion toggle.

## Run Locally

```bash
cd frontend
npm install
npm run dev
```

Build & lint:

```bash
npm run build
npm run lint
```
