# Component E release checks

Severity describes the original risk. Open items limit deployment.

| Area | Implementation | Regression tests | Behavior and status |
|---|---|---|---|
| E1 | Store.admit | test_store | Unique scope and fingerprint. Medium, platform must supply trusted subjects. |
| E2 | Store.advance, recover | test_store, test_infrastructure | Version checks and atomic outcomes. High, expired runs now close without retrying external calls. Schedule recovery in long-lived deployments. |
| E3 | Ledger.reserve, Store.account | test_controls, test_store | High, holds now journaled before dispatch. Uncertain costs require provider reconciliation. |
| E4 | controller.execute | test_controls, test_grounding | Three retrieval attempts and one repair. Medium, synchronous upstream functions must respect deadlines. |
| E5 | Rails.check, call_tool, resolve | test_rails | Partial OWASP coverage in SECURITY.md. High, extra detectors require explicit wiring. |
| E6 | telemetry.emit, integrations.telemetry | test_infrastructure, check_optional | Redacted timings. Low, external exporters and dashboards require deployment configuration. |
| E7 | routing.choose | test_infrastructure | Exact span first, then eligible model. Medium, rules uncalibrated. |
| E8 | Gateway.generate, Gemini.generate | test_infrastructure | High, active cancellation now interrupts cooperative adapters. Live pricing and credentials untested. |
| E9 | grounding.prepare, prompt, parse | test_grounding | Supported inputs only. Medium, requires atomic upstream records. |
| E10 | grounding.defect, check | test_grounding, test_delivery | Critical, fixed answer bypass removed. Direct quotation or injected entailment only. Independent calibration pending. |
| E11 | controller.execute | test_grounding | Bounded quotation repair rechecked. Low, no generative rewrite. |
| E13 | publication.assemble | test_grounding | Partial limitations preserve conflicts. Medium, assumes independent requirements. |
| E12 | PublishableResponse.serialize, Store.committed | test_grounding, test_infrastructure | Critical, refuse forged envelopes and legacy factual receipts. Recheck versions and authorization. Trust the platform, database and installed Python modules. |

The 15 synthetic scenarios cover expected dispositions. Repeat runs measure local latency, not independent observations. The numeric mutation sweep is a regression property, not a statistical confidence bound. No production false-acceptance claim is supported. Hosted batching, KV reuse, speculative decoding and parallel verification are deferred until workload measurements justify them. The hosted adapter requests JSON and records only observable timings.

The optional security environment includes Pillow 13.0.0 transitively. pip-audit flagged CVE-2026-137940 without a listed fix. E accepts no images and does not use ImageMath. Keep this environment isolated pending a patched release. The standalone image has no optional libraries.

## Release validation, phases 12–16

- E1–E4. Store.admit applies a per-tenant active limit after deduplication. Service maintenance calls recover every 30 seconds between requests. dispatch.bounded limits waits on C and D with 16 daemon slots. Expiry cannot guarantee that remote work stopped. See test_controls for quota, overrun and blocked adapter cases.
- E5–E6. Runtime wires privacy, dialog and telemetry. check_optional verifies actual in-memory spans and histograms. Colang covers a narrow intent. External dashboards and Langfuse remain unvalidated. The full runtime image includes the outstanding Pillow advisory via FastEmbed. No image input is accepted. Keep this image out of general production until reviewed.
- E7–E10. Runtime uses a fixed synthetic question and authorized leave evidence. Gemini 3.1 Flash-Lite returned a structured claim. One successful smoke took 1.02 s (21 input and 39 output tokens). A separate complete run took 7.81 s (62 and 52 tokens). An earlier timeout and a retired endpoint were observed. Costs are estimates. No streamed timing or meaningful provider percentiles are available.
- E10. Entailment uses Apache-2.0 MiniLM NLI with an 8-bit ONNX CPU graph. The existing ONNX runtime avoids a second serving stack. No comparative benchmark of MiniCheck, HHEM or AlignScore was performed. Six calibration pairs selected 0.99. validation.py tested 200 positive and 250 negative pairs with zero mismatches plus 80 blocked inputs. The templates share structure and are not independent human labels. No population error bound follows. Local inference median 2.30 ms and p95 2.41 ms in the initial run. Inputs over 512 tokens fail closed. No broad multilingual or general relevance guarantee.
- E11–E13. test_grounding checks one targeted multi-source retry and mandatory re-verification, including rejection by the independent judge. Dependent claims require their prerequisites. Trusted platform code supplies judges, policy, identity and the canonical lookup. The standalone runtime has no independent second model, so escalation is unavailable there. Python object integrity and controlled database access remain trust assumptions.

Release blockers include independent evaluation, broader relevance and long-context validation, real independent escalation, optional dependency remediation and operational exporter configuration. No public production endpoint is authorized.
