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
