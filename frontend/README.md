# Grounded RAG Harness — Frontend (Integrated)

Interactive **React + TypeScript + Three.js** workbench connected to the live FastAPI backend bridge (`rag_api/`).

- **Deployed Backend (Render):** https://aegisrag-3bk5.onrender.com
- **API Health Check:** https://aegisrag-3bk5.onrender.com/api/health
- **API Docs (Swagger):** https://aegisrag-3bk5.onrender.com/docs

## Features
- **3D Topology Overview** — Interactive Three.js WebGL architecture flow (`A → B` offline intake and `E → C ⇄ B → D → E` online runtime) plus a live **3D Vector Space** projection reflecting ACL/tenant visibility.
- **Query Harness Console** — Full controls for Component C (`hybrid`/`keyword`, `rrf_k`, weights, refinement rungs 1–2), Component D (`as_of`, reranker, verifier, token budget), and Component E (`provider_route`, `entailment_mode`, budgets, fail-closed gate) with inline chunk-relative citation highlighting and copyable wire JSON.
- **Ingestion & Protection Studio** — File upload & presets through Component A (normalizer, `secret_spans`, PII masking, `NormalizedDocument` v1.0) and Component B (`enrich`, `chunk_with_origins`, live `A ∩ B` ACL narrowing quarantine check).
- **Corpus, ACL & Lifecycle** — Filterable document table, live ACL mutation, lifecycle transitions (`ACTIVE`/`SUPERSEDED`/`DELETED`), `ChunkOrigin` segment maps, and SVD 3D embedding view.
- **Evidence & Fail-Closed Gates** — Live tamper checks invoking `component_e.b_registry.lookup_chunk_to_source` and `Source.citation()`.
- **Contracts, Errors & Telemetry** — Live disk schemas, `ErrorCode` enum catalog, latency breakdown, security audit stream, and Reduced Motion toggle.

## Deploy Frontend on Vercel
- **Root Directory:** `frontend`
- **Framework Preset:** `Vite`
- **Build Command:** `npm run build` | **Output Directory:** `dist`
- `frontend/vercel.json` automatically rewrites `/api/*` → `https://aegisrag-3bk5.onrender.com/api/*` (zero extra env vars required).
- Optional override: set `VITE_API_URL` to point at a different backend origin.

## Run Locally

```bash
# Terminal 1 — FastAPI Backend (repo root)
python -m uvicorn rag_api.server:app --host 127.0.0.1 --port 8000

# Terminal 2 — React + Vite Frontend (proxies /api -> localhost:8000)
cd frontend
npm install
npm run dev
```

Build & lint:

```bash
npm run build
npm run lint
```
