"""Build B's wheel, install it into a clean virtualenv outside the repository that also holds an
unrelated top-level package called `app`, and run scripts/smoke_installed.py there.

Usage: python scripts/packaging_smoke.py      (needs `uv`; no database, no component_a import)

Dependency versions are those of uv.lock. The tokenizer is taken from the Hugging Face cache, or
downloaded once.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECORD = ROOT / "tests" / "component_b" / "fixtures" / "component_a" / "handbook_pdf.json"


def run(*command: object, cwd: Path) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "VIRTUAL_ENV")}
    done = subprocess.run(
        [str(c) for c in command], cwd=cwd, env=env, capture_output=True, text=True
    )
    if done.returncode:
        raise SystemExit(f"failed: {' '.join(map(str, command))}\n{done.stdout}\n{done.stderr}")
    return done.stdout


def main() -> None:
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv is required")
    with tempfile.TemporaryDirectory(prefix="b-packaging-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp).resolve()
        assert ROOT not in work.parents, "the virtualenv must be outside the repository"

        # build from a copy, so no stale build/ directory can add files to the wheel
        source = work / "source"
        source.mkdir()
        for name in ("pyproject.toml", "README.md"):
            shutil.copy(ROOT / name, source)
        shutil.copytree(
            ROOT / "component_b", source / "component_b",
            ignore=shutil.ignore_patterns("__pycache__"),
        )  # fmt: skip
        run(uv, "build", "--wheel", "--out-dir", work / "dist", source, cwd=work)
        (wheel,) = (work / "dist").glob("*.whl")

        venv = work / "venv"
        run(uv, "venv", venv, "--python", f"{sys.version_info[0]}.{sys.version_info[1]}", cwd=work)
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        pins = work / "constraints.txt"
        run(
            uv, "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes",
            "--project", ROOT, "--output-file", pins, cwd=work,
        )  # fmt: skip
        run(uv, "pip", "install", "--python", python, wheel, "--constraints", pins, cwd=work)

        site = run(python, "-c", "import sysconfig;print(sysconfig.get_path('purelib'))", cwd=work)
        unrelated = Path(site.strip()) / "app"
        unrelated.mkdir()
        (unrelated / "__init__.py").write_text('OWNER = "unrelated"\n', encoding="utf-8")

        for path in (ROOT / "scripts" / "smoke_installed.py", RECORD,
                     RECORD.with_suffix(".manifest.json")):  # fmt: skip
            shutil.copy(path, work)
        smoke = (work / "smoke_installed.py", work / RECORD.name,
                 work / RECORD.with_suffix(".manifest.json").name)  # fmt: skip
        print(run(python, "-I", *smoke, ROOT, cwd=work), end="")


if __name__ == "__main__":
    main()
