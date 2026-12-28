"""Stage 05, OCR: scanned PDF pages are read with Tesseract, and pages with text in images are flagged.

Whole-page OCR in v1.0 (region-level OCR and merging come in v1.1):

- A page with no usable text layer (a scan, a text layer that cannot be decoded, or a page the PDF
  parser could not read) is rendered with pypdfium2 at ocr_dpi and read with Tesseract.
    words found              -> status ok, extraction_method "ocr", one paragraph block per paragraph;
                                mean word confidence under ocr_min_confidence adds LOW_OCR_CONFIDENCE
    no words and no ink      -> status blank: there is nothing on the page
    no words but ink         -> status failed, with an OCR_FAILED page error
- A page with native text and an image is read the same way, only as a check. If OCR finds at least
  mixed_page_min_extra_words words the native text lacks, the page keeps its native text once, becomes
  extraction_method "mixed" and gets IMAGE_TEXT_MAY_BE_MISSING, which makes the document partial.
- A page whose OCR times out is tried again, up to max_attempts in all. Another attempt cannot help a
  page that simply has no readable words, so that is not retried.
- A missing Tesseract or language pack is a setup problem, not a document problem: the job stops with
  POLICY_UNAVAILABLE.

OCR text is masked in stage 06 like any other text.
"""
import re
from dataclasses import dataclass, field
from importlib.metadata import version

import pypdfium2 as pdfium
import pytesseract
from pytesseract import Output

from app.config import Settings
from app.parsers.base import BlockIds, ParseResult
from app.schemas.errors import ErrorCode, IngestionError, WarningCode
from app.schemas.output import Block, Location, Page, PageError, PageWarning

WORD = re.compile(r"\w+")
BLANK_INK_RATIO = 0.001        # under 0.1 % dark pixels and no words: a blank page, not a failure
CHECK_MIN_CONFIDENCE = 50      # weaker words do not count as image text in the mixed-page check

OCR_FAILED_MESSAGE = "OCR could not read the page"
LOW_CONFIDENCE_MESSAGE = "OCR confidence on the page is below the configured threshold"
IMAGE_TEXT_MESSAGE = "An image on the page may hold text that is not included"


class OcrTimeout(Exception):
    """Tesseract took longer than ocr_timeout_per_page_seconds."""


@dataclass
class OcrResult:
    paragraphs: list[str] = field(default_factory=list)
    confidence: float | None = None     # mean word confidence, 0 to 100
    words: set[str] = field(default_factory=set)   # confident words, lower case, for the mixed-page check
    ink: float = 0.0                    # share of dark pixels on the rendered page


def _ink(image) -> float:
    histogram = image.histogram()       # a grayscale image has 256 bins, dark to light
    return sum(histogram[:128]) / max(sum(histogram), 1)


def _tesseract(image, settings: Settings) -> dict:
    try:
        return pytesseract.image_to_data(image, lang=settings.ocr_languages, output_type=Output.DICT,
                                         timeout=settings.ocr_timeout_per_page_seconds)
    except pytesseract.TesseractNotFoundError:
        raise IngestionError(ErrorCode.POLICY_UNAVAILABLE)          # Tesseract is not installed
    except pytesseract.TesseractError as err:
        if "language" in str(err).lower():
            raise IngestionError(ErrorCode.POLICY_UNAVAILABLE)      # a language pack is missing
        raise
    except RuntimeError as err:
        if "timeout" in str(err).lower():
            raise OcrTimeout
        raise


def read_image(image, settings: Settings) -> OcrResult:
    """Tesseract's words grouped into its paragraphs. Marks with no letters or digits are dropped."""
    data = _tesseract(image, settings)
    groups: dict[tuple, list[str]] = {}
    confidences, words = [], set()
    for i, word in enumerate(data["text"]):
        confidence = float(data["conf"][i])
        if confidence < 0 or not any(ch.isalnum() for ch in word):
            continue                                                 # layout rows and stray marks
        groups.setdefault((data["block_num"][i], data["par_num"][i]), []).append(word)
        confidences.append(confidence)
        if confidence >= CHECK_MIN_CONFIDENCE:
            words.update(WORD.findall(word.lower()))
    return OcrResult(paragraphs=[" ".join(ws) for ws in groups.values()],
                     confidence=sum(confidences) / len(confidences) if confidences else None,
                     words=words, ink=_ink(image))


def read_page(document, number: int, settings: Settings) -> OcrResult | None:
    """Render one page and read it. None when every attempt timed out or the page could not be drawn."""
    for _ in range(settings.max_attempts):
        try:
            page = document[number - 1]
            try:
                image = page.render(scale=settings.ocr_dpi / 72, grayscale=True).to_pil()
            finally:
                page.close()
            return read_image(image, settings)
        except OcrTimeout:
            continue                                                 # another attempt may finish in time
        except IngestionError:
            raise
        except Exception:
            return None                                              # this page cannot be drawn or read
    return None


def _heading_path_before(pages: list[Page], index: int) -> list[str]:
    """The heading path in force where a page starts: that of the last block on an earlier page."""
    for page in reversed(pages[:index]):
        if page.blocks:
            return list(page.blocks[-1].heading_path)
    return []


def _ocr_page(number: int, result: OcrResult, heading_path: list[str], label: str | None) -> Page:
    next_id = BlockIds(f"p{number}")
    blocks = [Block(block_id=next_id(), type="paragraph", text=text, heading_path=heading_path)
              for text in result.paragraphs]
    return Page(page_number=number, page_label=label, location=Location(kind="page", start=number, end=number),
                status="ok", extraction_method="ocr", text="\n\n".join(b.text for b in blocks), blocks=blocks)


def _empty_page(page: Page, status: str) -> Page:
    return page.model_copy(update={"status": status, "extraction_method": "none", "text": "", "blocks": []})


def apply_ocr(data: bytes, parsed: ParseResult, settings: Settings) -> int:
    """Runs OCR where the PDF parser asked for it, updating pages, warnings and page errors in place.

    Returns the number of pages OCR ran on, for the stage's log line.
    """
    targets = sorted(set(parsed.needs_ocr) | set(parsed.image_pages))
    if not targets:
        return 0
    try:
        document = pdfium.PdfDocument(data)
    except Exception:
        document = None                                              # nothing can be rendered
    try:
        results = {n: read_page(document, n, settings) if document else None for n in targets}
    finally:
        if document is not None:
            document.close()

    pages, errors, warnings = parsed.pages, parsed.errors, parsed.warnings
    for number in parsed.needs_ocr:
        result, index = results[number], number - 1
        errors[:] = [e for e in errors if e.page_number != number]   # replaced by what OCR found
        if result and result.paragraphs:
            pages[index] = _ocr_page(number, result, _heading_path_before(pages, index), pages[index].page_label)
            if result.confidence is not None and result.confidence < settings.ocr_min_confidence:
                warnings.append(PageWarning(code=WarningCode.LOW_OCR_CONFIDENCE, page_number=number,
                                            message=LOW_CONFIDENCE_MESSAGE))
        elif result and result.ink < BLANK_INK_RATIO:
            pages[index] = _empty_page(pages[index], "blank")
        else:
            pages[index] = _empty_page(pages[index], "failed")
            errors.append(PageError(code=ErrorCode.OCR_FAILED, page_number=number, message=OCR_FAILED_MESSAGE))

    for number in parsed.image_pages:
        result, index = results[number], number - 1
        native = set(WORD.findall(pages[index].text.lower()))
        if result is None or len(result.words - native) >= settings.mixed_page_min_extra_words:
            if result is not None:                                    # unchecked pages keep "native"
                pages[index] = pages[index].model_copy(update={"extraction_method": "mixed"})
            warnings.append(PageWarning(code=WarningCode.IMAGE_TEXT_MAY_BE_MISSING, page_number=number,
                                        message=IMAGE_TEXT_MESSAGE))

    errors.sort(key=lambda e: e.page_number or 0)
    warnings.sort(key=lambda w: (w.page_number or 0, w.code.value))
    parsed.extractors["ocr"] = _tesseract_version()
    parsed.extractors["render"] = f"pypdfium2-{version('pypdfium2')}"
    return len(targets)


def _tesseract_version() -> str:
    try:
        return f"tesseract-{pytesseract.get_tesseract_version()}"
    except Exception:
        return "tesseract"
