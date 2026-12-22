# Component E foundation

Run `python3 -m unittest discover -s component_e/tests -v` from the repository root
with Python 3.11+ and SQLite. No credentials or third-party packages are required.

```python
from pathlib import Path
from component_e.contracts import Config, Identity, Request
from component_e.controller import MockC, MockD, QUESTION, execute
from component_e.store import Store

store = Store(Config(Path("db.sqlite3")))
identity = Identity("alice", "demo", frozenset({"staff"}))  # fixture only
run = execute(store, identity, Request("example", QUESTION), MockC(), MockD())
print(run.outcome, [event.stage.value for event in store.history(run.run_id)])
```

Supply identity separately from trusted middleware. The provisional C interface
uses the user, tenant and subjects from C's integration guide. It reduces mock
hits to references. The D fixture provides one value and citation. Adapters
should represent processing failures as error statuses. Empty retrieval or
insufficient evidence leads to abstention. Only the fixed color question,
value and matching source pass the fixture check. Verified here describes
that local comparison only. Semantic verification and the API writer remain pending.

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
is in memory and does not survive process exit. Costs use millionths of USD.

C receives the deadline, attempt, seen references and D's missing requirements.
Refinement stops at three attempts or repeated evidence. Whitespace repair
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
request fingerprint. Only the fixed public fixture answer and canonical
citation can pass the output check. The envelope supports partial results,
though this single-claim fixture cannot produce one. General document
publication requires source revalidation, current authorization and output
scanning before enabling it. No hosted models or telemetry services are wired.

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
