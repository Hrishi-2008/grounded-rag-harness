"""B's wheel works on its own (scripts/packaging_smoke.py)."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.packaging
def test_the_installed_wheel_builds_chunks_beside_an_unrelated_app_package():
    if shutil.which("uv") is None:
        pytest.skip("uv is not installed")
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "packaging_smoke.py")],
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.startswith("ok: ")
