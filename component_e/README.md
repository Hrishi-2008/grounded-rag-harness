# Component E foundation

Run `python3 -m unittest discover -s component_e/tests -v` from the repository root
with Python 3.11+ and SQLite. No credentials or third-party packages are required.

```python
from pathlib import Path
from component_e.contracts import Config, Identity, Request
from component_e.controller import execute
from component_e.synthetic import MockC, MockD, QUESTION, lookup
from component_e.store import Store

store = Store(Config(Path("db.sqlite3")), lookup=lookup)
identity = Identity("alice", "demo", frozenset({"staff"}))  # fixture only
run = execute(store, identity, Request("example", QUESTION), MockC(), MockD())
print(run.outcome, [event.stage.value for event in store.history(run.run_id)])
```

Supply identity separately from trusted middleware. The provisional C interface
uses the user, tenant and subjects from C's integration guide. It reduces mock
hits to references. The D fixture provides one value and citation. Adapters
should represent processing failures as error statuses. Empty retrieval or
insufficient evidence leads to abstention. The demo passes synthetic spans through the ordinary verification path.

Use a local file for SQLite. Admission scopes keys by tenant and user and
fingerprints the exact query, optional absolute Unix expiry in milliseconds
and sorted subjects. An expired request is rejected before lookup. Matching
replays return the latest snapshot, including in-progress runs. Only the
creator executes. SQLite serializes writers before checking the version and
operation ID. Each event is a snapshot. FINALIZING preserves the sole terminal
decision. The store retains identifiers and fingerprints, without query text.

## Execution controls

Each synchronous run shares a thread-safe ledger through context.controls.
Reserve worst-case usage before dispatch. Commit observed usage or release
unused holds. Keep uncertain calls reserved until reconciliation. The ledger
uses an in-process lock and journals changes to SQLite. Store.recover() closes expired runs and marks outstanding holds uncertain. Costs use millionths of USD.

C receives the deadline, attempt, seen references and D's missing requirements.
Refinement stops at three attempts or repeated evidence. Targeted extractive repair
gets one pass and requires verification again. Cancellation uses a threading.Event
checked between stages. Blocking adapters must honor the remaining deadline.
The public fixture policy permits no external providers. Tool registrations
bind tenant, allowed subjects, classification and argument validation.

## Inference and publication

The fixture runs without a model. For other routes, inject async provider
adapters into Gateway and explicitly allow the provider and data class.
Each request reserves a maximum charge including one call and one attempt.
The gateway allows one fallback, limits concurrent dispatch, and retains
uncertain usage on timeout or task cancellation. Adapters must cooperate
with asyncio cancellation. Provider output remains untrusted.

Pass a sink to execute or Gateway for structured observations. The default
Python logger records stage timings, identifiers, usage and outcomes. It
omits prompts, request keys, identity and generated text.

Read JSON with store.committed(identity, request, run.run_id). The receipt
and terminal event commit together. Reads require the original scope and
request fingerprint. For evidence-backed runs configure Store with a trusted lookup function.
Reads of grounded
answers verify the body digest and recheck access and source versions.
Earlier receipts without a stored digest fail closed. Use a fresh database
for evaluation.

### Hosted inference

Register a Gemini adapter with an approved model ID, current prices in
millionths of USD per million tokens, and an authenticated asynchronous
HTTP client configured for the Google endpoint. Keep credentials in the
client headers and disable redirects. Reserve at least the prompt's UTF-8
byte count as an input estimate plus headroom for provider overhead.
Account for total tokens beyond the prompt, including hidden output use.
The adapter assumes standard token pricing. Configure specialized billing
separately. Local rate limits apply per model and gateway instance.

Telemetry reports elapsed and queue times locally. Per-attempt usage and
cache hits come from adapters. TTFT and TPOT remain absent for buffered
responses. Group events by iteration and reason for fallback and error rates.
Tests exercise an HTTP double without sending traffic to a hosted model.

## Evidence-backed runs

Use ComponentC(kb) from component_e.retrieval with the team's c_retrieval
package on PYTHONPATH. D receives the original result via Retrieval.upstream.
Until D ships its schema, an injected assessor returns Assessment with a
Package of independent requirements. See tests/test_grounding.py for a
complete example. Each citation refers to an entire atomic source record,
including context and table headers. Arbitrary partial spans are refused.
D owns relevance and sufficiency. Return ambiguous requirements for
clarification and mark conflicts explicitly. A trusted resolver must supply
current tenant, subjects, classification and canonical text at each lookup.

Run execute in a synchronous worker. Exact quotations retain all qualifiers.
Synthesis requires a gateway, ordered model names and an injected local
entailment judge. Unsupported requirements stay out of prompts. A second
independent judge is mandatory for multi-source or high-risk paraphrases.
The default accepts no paraphrases. No trained model or threshold has been
validated. If possible a defective claim is replaced with a full quotation
and checked again. Read only Store.committed after execution.

Run python3 -m component_e.evaluation for synthetic claim checks and local
latency versus a number-matching decision baseline. These cases are regression
checks, not a production accuracy measurement. The C integration test skips
when its package is absent. For monitoring, aggregate Observation events by
stage and outcome for latency, abstention and failure rates. Live dashboards,
external usage reconciliation and hosted model calibration remain deployment
work. Keep database access private because committed text is persisted.

## Independent deployment

From the repository root run:

```sh
docker build -t component-e:local component_e
docker run --rm --read-only --cpus=1 --memory=256m -v component-e-data:/data -p 127.0.0.1:8080:8080 -e COMPONENT_E_MODE=demo component-e:local
```

GET /health and /ready check process and SQLite access. POST /query accepts
`{"query":"What is the fixture color?"}` and an optional Idempotency-Key header.
Only expose this single-identity demonstration on loopback. SIGTERM ends
the server after the active request. SQLite initializes missing tables at
startup. Back up the database before upgrading.

For testing run `python3 -m component_e.benchmark` and the unit suite above.
Optional checks run with
`uv run --no-project --python 3.12 --with-requirements component_e/optional.lock python -m component_e.check_optional`.
See AUDIT.md before enabling optional packages. For production use the
authenticated platform with explicit Store lookup, controls and provider
configuration. The standalone server refuses non-demo startup. Pass
privacy() as Store rails, dialog()(query) as dialog_allowed and telemetry()
as the sink to enable the optional adapters. Keep secrets in the calling
platform's environment.

## Live synthetic validation

Use Python 3.12 and optional.lock. The root .env stays outside the build context.
Set GEMINI_API_KEY there with file permissions 0600. Run the opt-in check with
`uv run --no-project --python 3.12 --with-requirements component_e/optional.lock python -m component_e.live`.
This sends a synthetic prompt and can consume provider quota.

Download tokenizer.json and onnx/model_qint8_arm64.onnx from
[cross-encoder/nli-MiniLM2-L6-H768](https://huggingface.co/cross-encoder/nli-MiniLM2-L6-H768/tree/b95119ce93d3e065de6214e38cd4a97b0f2f2c6d)
to an external directory as tokenizer.json and model.onnx. Entailment checks both digests.
Build with `docker build -f component_e/Dockerfile.runtime -t component-e:runtime component_e`.
Mount the model directory read-only at /model and provide a read-only runtime secret file
accessible to UID 10001 at /run/secrets/provider using the same key=value format.
Set NLI_ROOT=/model, GEMINI_KEY_FILE=/run/secrets/provider and COMPONENT_E_MODE=synthetic-live.
Keep port 8080 on loopback, allow two CPUs and 2 GiB, and persist /data.
The synthetic question is "How many days do staff receive after probation?".
Use `python -m component_e.validation /model` in the runtime image for offline evaluation.
This is a separate deployment from the credential-free demo. See AUDIT.md for release blockers.

### Request and retry limits

Admission accepts up to 2,000 Unicode characters per query. HTTP returns 413
for an oversized query within the transport body limit. Retrieval, including
refinement, has a total budget of three calls. A retryable backend_timeout or
backend_failure can repeat the same search once if more than 100 ms remain.
Other errors stop the run. Telemetry records allowlisted causes, retries and
idempotent reuse without backend messages. Reuse still requires fresh delivery
checks against request expiry and current access.
