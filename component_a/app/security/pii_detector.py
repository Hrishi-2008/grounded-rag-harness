"""Personal data detection with Presidio and the spaCy model en_core_web_lg.

Policy labels (settings.pii_categories) map to Presidio entities. Government IDs cover India (PAN,
Aadhaar, passport, voter ID) and the US (SSN); the India recognizers are not loaded by default, so they
are added here. Complete postal addresses are a known gap until a tested recognizer passes.
"""
import logging
from functools import lru_cache

import spacy.util
import tldextract.tldextract as _tldextract
from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    InAadhaarRecognizer, InPanRecognizer, InPassportRecognizer, InVoterRecognizer,
)

from app.schemas.errors import ErrorCode, IngestionError

logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)   # its start-up notices are not our events

# Component A makes no network calls. Presidio's email check asks tldextract for the domain suffix list,
# which by default is downloaded; use the copy bundled with tldextract instead, and write no cache files.
_tldextract.TLD_EXTRACTOR = _tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, fallback_to_snapshot=True)

LABEL_ENTITIES = {                         # policy label -> Presidio entities
    "PERSON": ["PERSON"],
    "EMAIL": ["EMAIL_ADDRESS"],
    "PHONE": ["PHONE_NUMBER"],
    "GOV_ID": ["US_SSN", "IN_PAN", "IN_AADHAAR", "IN_PASSPORT", "IN_VOTER"],
}
ENTITY_LABELS = {entity: label for label, entities in LABEL_ENTITIES.items() for entity in entities}


def _pan_recognizer() -> InPanRecognizer:
    """Presidio's PAN recognizer without its catch-all pattern (score 0.01). That pattern matched any
    10-character token with four digits, such as the date 2026-12-23, and its regular expression takes
    seconds per page on long text. The formats a real PAN uses are kept."""
    return InPanRecognizer(patterns=[p for p in InPanRecognizer.PATTERNS if p.score >= 0.1])


@lru_cache(maxsize=2)
def _analyzer(model: str) -> AnalyzerEngine:
    nlp = NlpEngineProvider(nlp_configuration={
        "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": model}],
    }).create_engine()
    registry = RecognizerRegistry()
    registry.load_predefined_recognizers(nlp_engine=nlp)
    for recognizer in (_pan_recognizer(), InAadhaarRecognizer(), InPassportRecognizer(), InVoterRecognizer()):
        registry.add_recognizer(recognizer)
    return AnalyzerEngine(nlp_engine=nlp, registry=registry)


def load_analyzer(model: str) -> AnalyzerEngine:
    """Loads once per process (the model takes a few seconds). A missing model stops the job.

    The model must already be installed: Presidio would otherwise try to download it and exit.
    """
    if not spacy.util.is_package(model):
        raise IngestionError(ErrorCode.POLICY_UNAVAILABLE)
    try:
        return _analyzer(model)
    except Exception:
        raise IngestionError(ErrorCode.POLICY_UNAVAILABLE)


def entities_for(labels: list[str]) -> list[str]:
    return [entity for label in labels for entity in LABEL_ENTITIES.get(label, [])]


# spaCy refuses text over 1,000,000 characters and needs a lot of memory for long text, so long text is
# read in windows. Neighbouring windows share WINDOW_OVERLAP characters, so a value that crosses a
# window boundary is still found whole in one of them.
MAX_ANALYSIS_CHARS = 100_000
WINDOW_OVERLAP = 200


def _windows(length: int) -> list[tuple[int, int]]:
    if length <= MAX_ANALYSIS_CHARS:
        return [(0, length)]
    step = MAX_ANALYSIS_CHARS - WINDOW_OVERLAP
    return [(start, min(start + MAX_ANALYSIS_CHARS, length)) for start in range(0, length - WINDOW_OVERLAP, step)]


def pii_spans(analyzer: AnalyzerEngine, text: str, entities: list[str],
              min_score: float = 0.3) -> list[tuple[int, int, str]]:
    """(start, end, label) for every finding scored at least min_score, possibly overlapping."""
    if not text.strip() or not entities:
        return []
    spans = []
    for start, end in _windows(len(text)):
        spans += [(start + r.start, start + r.end, ENTITY_LABELS[r.entity_type])
                  for r in analyzer.analyze(text=text[start:end], language="en", entities=entities,
                                            score_threshold=min_score)]
    return spans
