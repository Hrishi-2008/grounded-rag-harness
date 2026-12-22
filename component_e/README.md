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
that local comparison only. No semantic verifier, response or API writer exists.

Use a local file for SQLite. Admission scopes keys by tenant and user and
fingerprints the exact query, optional absolute Unix expiry in milliseconds
and sorted subjects. An expired request is rejected before lookup. Matching
replays return the latest snapshot, including in-progress runs. Only the
creator executes. SQLite serializes writers before checking the version and
operation ID. Each event is a snapshot. FINALIZING preserves the sole terminal
decision. The store retains identifiers and fingerprints, without query text.

Worker recovery, active cancellation, retry paths, resource accounting and
deadline propagation remain future work. A process interruption may leave a
run in progress. Production C/D mappings and publication checks are pending.
