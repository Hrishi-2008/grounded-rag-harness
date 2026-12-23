"""Runs the 20 test-plan scenarios, the risky-content files and the full test suite, and writes the test
report for the handoff: reports/test_report.md.

Run from the component_a folder:  python -m scripts.run_scenarios
The checks are the same ones pytest runs (tests/scenarios.py). The report holds codes, statuses, page
numbers and counts only. Synthetic files only.
"""
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from app.config import Settings
from tests.scenarios import RISKY_FILES, SCENARIOS, ScenarioFailed, check_risky

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "test_report.md"
PACKAGES = ["pydantic", "pdfplumber", "pypdfium2", "pypdf", "python-docx", "beautifulsoup4", "pytesseract",
            "presidio_analyzer", "spacy", "en_core_web_lg", "yara-x", "pytest"]

KNOWN_GAPS = [
    "Complete postal addresses are not masked yet: there is no tested ADDRESS recognizer.",
    "Secret formats outside the six tested rules can be missed.",
    "YARA-X rules catch only the risks they describe. A clean scan is not proof that a file is safe.",
    "Names come from a language model. Some are missed, such as a first name on its own, and some other "
    "words are taken for names, such as a ticket reference after the word \"Ticket\".",
    "OCR reads whole pages. A page with native text and more text inside an image keeps only its native "
    "text, and the document is held as partial. Region-level OCR comes in v1.1.",
    "OCR can misread characters, numbers included. Pages under ocr_min_confidence carry "
    "LOW_OCR_CONFIDENCE, but a confident misread is not flagged. Check sample pages against originals.",
    "Scanned pages give paragraphs only: headings and tables are not detected on them.",
    "A logo or picture holding three or more words that the page text lacks makes the page mixed and the "
    "document partial. If that holds back complete documents, raise mixed_page_min_extra_words.",
    "Masking long text is slow: about 3 seconds per 100,000 characters for each of its two passes on the "
    "test machine.",
]

DEFERRED = [
    ("Region-level OCR and merging; restore the original test 03", "A", "v1.1"),
    ("A tested recognizer for complete postal addresses (ADDRESS)", "A", "v1.1"),
    ("Evaluate detect-secrets against the regex rules", "A", "v1.1"),
    ("More YARA-X rules as new risks are found", "A", "Each new risk"),
    ("Optional tooling: Docker, Ruff, pytest-cov, GitHub Actions", "A", "v1.1"),
    ("Metrics dashboard", "Team", "Once the observability stack is chosen"),
    ("Character positions inside blocks (schema 1.1)", "A with D", "If D needs them"),
    ("Shared database or PostgreSQL", "Team", "If several workers write at once"),
    ("HTTP API (FastAPI)", "Team", "Only if the team chooses HTTP"),
]

OPEN_ITEMS = [
    ("Integration with B: B's chunker loads the records in contracts/pipeline/ and B's tests pass",
     "A and B", "When B's chunker is ready"),
    ("Trace one indexed passage back to its source page with B and D "
     "(`python -m scripts.trace_passage` gives A's side)", "A, B and D", "At the handoff"),
    ("Team review before real uploads: antivirus coverage, an isolated worker with no network access, "
     "temporary storage, CPU and memory limits, page and pixel limits, licence review", "Team",
     "Before real uploads"),
]


def run_check(check) -> tuple[bool, str]:
    try:
        return True, check()
    except ScenarioFailed as err:
        return False, str(err)
    except Exception as err:                       # report the kind of error, never its content
        return False, f"error: {type(err).__name__}"


def run_pytest() -> tuple[int, int]:
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts="],
                          cwd=ROOT, capture_output=True, text=True)
    summary = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""

    def count(word: str) -> int:
        found = re.search(rf"(\d+) {word}", summary)
        return int(found.group(1)) if found else 0

    return count("passed"), count("failed") + count("error")


def tesseract_version() -> str:
    try:
        out = subprocess.run(["tesseract", "--version"], capture_output=True, text=True).stdout
        return out.splitlines()[0].replace("tesseract ", "") if out else "not found"
    except OSError:
        return "not found"


def machine() -> str:
    if platform.system() == "Darwin":
        return f"macOS {platform.mac_ver()[0]} ({platform.machine()})"
    return f"{platform.system()} {platform.release()} ({platform.machine()})"


def cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def main() -> int:
    settings = Settings.model_fields
    scenario_rows = [(s, *run_check(s.check)) for s in SCENARIOS]
    risky_rows = [(r, *run_check(lambda r=r: check_risky(r))) for r in RISKY_FILES]
    print("Running the full test suite...")
    passed, failed = run_pytest()
    scenarios_ok = sum(ok for _, ok, _ in scenario_rows)
    risky_ok = sum(ok for _, ok, _ in risky_rows)
    failures = [(f"Scenario {s.number}", note) for s, ok, note in scenario_rows if not ok] + \
               [(r.name, note) for r, ok, note in risky_rows if not ok]

    lines = [
        "# Component A test report",
        "",
        f"Contract v1.0 · pipeline {settings['pipeline_version'].default} · generated by "
        "`python -m scripts.run_scenarios`. Synthetic files only.",
        "",
        "## Result",
        "",
        f"- Test plan: **{scenarios_ok} of {len(SCENARIOS)} scenarios passed**, each run end to end through "
        "all eight stages.",
        f"- Risky content: **{risky_ok} of {len(RISKY_FILES)} files stopped as expected**.",
        f"- Full test suite (`pytest`): **{passed} passed, {failed} failed**.",
        f"- Failures: {'none' if not failures else len(failures)}.",
        "",
        "## Where it ran",
        "",
        "| Item | Version |",
        "| --- | --- |",
        f"| Run at | {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC |",
        f"| Machine | {machine()} |",
        f"| Python | {platform.python_version()} |",
        f"| Tesseract | {tesseract_version()} |",
    ]
    lines += [f"| {name} | {version(name)} |" for name in PACKAGES]
    lines += [
        "",
        "## The 20 scenarios",
        "",
        "| # | Scenario | Expected | Observed | Result |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [f"| {s.number} | {cell(s.name)} | {cell(s.expected)} | {cell(note)} | {'Pass' if ok else 'FAIL'} |"
              for s, ok, note in scenario_rows]
    lines += [
        "",
        "## Risky content",
        "",
        "| File | Expected | Observed | Result |",
        "| --- | --- | --- | --- |",
    ]
    lines += [f"| {cell(r.name)} | {r.expected.value}, {r.status} | {cell(note)} | {'Pass' if ok else 'FAIL'} |"
              for r, ok, note in risky_rows]
    lines += ["", "## Failures", ""]
    lines += [f"- {where}: {cell(note)}" for where, note in failures] or ["None."]
    lines += ["", "## Known gaps", ""] + [f"- {gap}" for gap in KNOWN_GAPS]
    lines += ["", "## Deferred work", "", "A is Sahasra M.", "", "| Item | Owner | Target |", "| --- | --- | --- |"]
    lines += [f"| {cell(item)} | {owner} | {target} |" for item, owner, target in DEFERRED]
    lines += ["", "## Open before sign-off", "", "| Item | Owner | When |", "| --- | --- | --- |"]
    lines += [f"| {cell(item)} | {owner} | {when} |" for item, owner, when in OPEN_ITEMS]
    lines += [
        "",
        "## Definition of Done",
        "",
        "| Item | Status | Evidence |",
        "| --- | --- | --- |",
        "| Strictly follows the agreed contract (v1.0) | Done | Every record is validated in stage 07; contract "
        "tests check that the schema and samples are current |",
        f"| Unit and contract tests are written and passing | {'Done' if not failed else 'Open'} | "
        f"{passed} passed, {failed} failed |",
        "| Failure and edge cases are tested | Done | Scenarios 02, 09 to 14, 17, 18 and 20, and the risky files |",
        "| Security and permission requirements are respected | Done for A; real uploads wait for the team "
        "review | Signed access context, masking with a second scan, quarantine, no network calls |",
        "| Provenance and citation metadata are preserved | Done | Page or location, block ID, heading path and "
        "provenance in every record (scenarios 01 to 05) |",
        "| Integrated with B; integration tests pass | Open | Waiting for B's chunker; see Open before sign-off |",
        "| Structured logs, traces and metrics are emitted | Done; the dashboard is deferred | One JSON line per "
        "stage with trace_id, ingestion_id, codes, counts and timings |",
        "| Technical documentation is complete and up to date | Done | README, contracts/schema and this report |",
        "",
    ]
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Scenarios: {scenarios_ok}/{len(SCENARIOS)} passed")
    print(f"Risky files: {risky_ok}/{len(RISKY_FILES)} stopped as expected")
    print(f"pytest: {passed} passed, {failed} failed")
    print(f"wrote {REPORT.relative_to(ROOT)}")
    return 0 if not failures and not failed else 1


if __name__ == "__main__":
    sys.exit(main())
