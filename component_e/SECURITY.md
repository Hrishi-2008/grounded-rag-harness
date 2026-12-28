# Component E controls

OWASP LLM Top 10 (2025) scope

- LLM01 injection, LLM02 disclosure and LLM05 output handling are partially mitigated. Screen untrusted text, restrict tool arguments, use plain text and canonical citations, and omit prompts from telemetry. Patterns cannot catch every encoding or identify all personal data.
- LLM06 excessive agency and LLM10 consumption are bounded within E through registered operations, scoped authorization, quotas and deadlines. Deployment rate controls remain necessary.
- LLM07 prompt leakage and LLM09 misinformation are partially addressed through minimal prompts, provenance checks and abstention. Keep credentials out of model context.
- LLM03 supply chain, LLM04 poisoning and LLM08 embedding weaknesses require platform and ingestion controls outside E. Source hashes alone cannot establish truth.

Pass the platform's trusted dialog decision to execute. For deployments using Presidio, supply Rails.extra_pii with a local analyzer callback returning true on a finding. Local rules conservatively block Aadhaar-shaped values even with a bad checksum. PAN detection validates format, not ownership. No external NLP models or NeMo runtime are required. A trusted source resolver must check current access on every lookup.
