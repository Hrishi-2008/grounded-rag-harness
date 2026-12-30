# Component B test console

Copy this `frontend` folder into the repo root, then:

    uv sync
    uv pip install streamlit
    docker compose up -d --wait
    uv run python -m component_b.store.migrate
    uv run streamlit run frontend/app.py

Try it with a pair from `tests/component_b/fixtures/component_a/` (`completed.json` and `completed.manifest.json`, tenant `acme`).

Automated check (throwaway database only, because it stores stand-in vectors):

    B_UI_OFFLINE=1 B_DATABASE_URL=<throwaway db> uv run pytest frontend/test_app.py

Adding, updating, deleting and listing failed documents need admin mode (PowerShell: `$env:B_UI_ADMIN="1"` before starting). This is a switch, not a login.

This is a local test tool. Anyone using it can choose any tenant and principals and run admin actions, so do not deploy it.
