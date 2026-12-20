# Component A: document ingestion and extraction

Component A turns uploaded PDF, DOCX, TXT, CSV and HTML files into validated, redacted
`NormalizedDocument` records (contract v1.0) for Component B. This folder holds all of A's code.

Status: **Phase 1 (foundation)**: settings, the contract models, four synthetic samples, the exported
JSON Schema, contract tests and the setup check. Phases 2 to 5 add intake, parsers, protection and OCR.

## Layout

```text
component_a/
  app/
    config.py               settings from COMPONENT_A_ environment variables (pydantic-settings)
    schemas/
      input.py              IngestionRequest
      output.py             NormalizedDocument v1.0 and the release check
      errors.py             the 16 error codes, warning codes, OutcomeRecord
      examples.py           the four synthetic samples
  contracts/
    schema/                 JSON Schema files for B (generated, do not edit by hand)
    samples/                completed.json, redacted.json, partial.json, failed.json (generated)
  scripts/
    export_contracts.py     regenerates contracts/ from the code
    setup_check.py          checks a machine is ready
  tests/
    contract/               the files B uses are valid and up to date
    unit/                   every contract guarantee is enforced
  requirements.txt          pinned versions (Python 3.11)
```

## Setup

Baseline: **Python 3.11** and **Tesseract 5 with English data**.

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

The setup check confirms Python 3.11, Tesseract with English data, the spaCy model, and that
"Paid leave is 20 days per year." is read back from a synthetic scanned page.

Tested setups, with identical Python package versions on both:

- Linux: Python 3.11.18, Tesseract 5.3.4, spaCy 3.8.21 with en_core_web_lg 3.8.0
- macOS 15.6.1 on Apple Silicon: Python 3.11.18 and Tesseract 5.5.6 from Homebrew

## Working on the contract

- The models in `app/schemas/` are the contract. Any change raises `schema_version` and is agreed
  with B and D first.
- After changing a model or a sample, run `python -m scripts.export_contracts` and commit the
  regenerated `contracts/` files. The contract tests fail if they are stale.
- Never put real documents, real personal data or real secrets in samples or tests.

## Git workflow

All of Component A's work is in `component_a/` on one branch, `component-a`, so other components can find
it at a glance. Each phase ends with a pull request from `component-a` into `main`.

```bash
git checkout component-a        # the first time: git checkout -b component-a
git pull origin main            # bring in main's latest changes, including merged pull requests
# ...work, then from the repository root:
git add component_a
git commit -m "Component A Phase N: what the phase delivers"
git push -u origin component-a
```

Open the pull request on GitHub (base `main`, compare `component-a`), describe what the phase delivers
and how it was tested, and ask B to review any change to the contract files.

## What B receives in Phase 1

`contracts/samples/*.json` and `contracts/schema/*.json`. B validates against the schema or imports
`app.schemas.NormalizedDocument` directly. A `failed.json`-style outcome record never reaches B; it shows
what A keeps for jobs that stop.
