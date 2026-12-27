"""Setup check for Component A. Run on every clean setup:  python -m scripts.setup_check

Checks: Python version, Tesseract with English data, the spaCy model, and that a known sentence
is read back from a synthetic scanned page (Pillow -> PDF -> pypdfium2 -> Tesseract).
Exit code 0 means the machine is ready.
"""
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

SENTENCE = "Paid leave is 20 days per year."


def check(name: str, ok: bool, detail: str) -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return ok


def main() -> int:
    results = [check("python", sys.version_info[:2] in ((3, 11), (3, 12)), f"{platform.python_version()} (3.11 or 3.12)")]

    try:
        version = subprocess.run(["tesseract", "--version"], capture_output=True, text=True).stdout.splitlines()[0]
        langs = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout.split()
        results.append(check("tesseract", "eng" in langs, f"{version}; English data {'found' if 'eng' in langs else 'missing'}"))
    except (FileNotFoundError, IndexError):
        results.append(check("tesseract", False, "not installed or not on PATH"))

    try:
        import spacy
        from app.config import Settings
        model = Settings.model_fields["spacy_model"].default
        nlp = spacy.load(model)
        results.append(check("spacy model", True, f"{model} {nlp.meta.get('version', '')} on spaCy {spacy.__version__}"))
    except Exception as exc:  # noqa: BLE001 - report any setup problem plainly
        results.append(check("spacy model", False, f"{type(exc).__name__}: {exc}"))

    try:
        import pypdfium2
        import pytesseract
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("L", (1700, 400), 255)
        ImageDraw.Draw(img).text((60, 150), SENTENCE, fill=0, font=ImageFont.load_default(size=56))
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "scan.pdf"
            img.save(pdf_path, "PDF", resolution=150)          # an image-only page, like a scan
            pdf = pypdfium2.PdfDocument(str(pdf_path))
            page = pdf[0]
            image = page.render(scale=300 / 72).to_pil()
            text = " ".join(pytesseract.image_to_string(image, lang="eng").split())
            pdf.close()
        results.append(check("synthetic scan", SENTENCE in text, f"read back: {text!r}"))
    except Exception as exc:  # noqa: BLE001
        results.append(check("synthetic scan", False, f"{type(exc).__name__}: {exc}"))

    print("READY" if all(results) else "NOT READY: fix the FAIL lines above")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
