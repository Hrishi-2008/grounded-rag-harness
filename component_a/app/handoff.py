"""The handoff to Component B: two streams that never mix.

handoff(result, tracker) turns whatever ingest() returned into exactly one of:
  Delivery      for B's index: a released NormalizedDocument bound to its representation descriptor
  IntakeNotice  for intake control: held, duplicate, rejected, quarantined or failed; never indexed

A Delivery is always built from what A's tracker stored, so B receives exactly the record A kept, and
redeliver() can send the same Delivery again after a timeout without ingesting anything again.
acknowledge() records B's receipt. Neither starts, repeats or fails an ingestion.
"""
from app.ingestion.version_tracker import VersionTracker
from app.pipeline import HeldRecord
from app.schemas.companion import Delivery, IntakeNotice, Receipt
from app.schemas.errors import ErrorCode, OutcomeRecord, WarningCode
from app.schemas.output import NormalizedDocument
from app.utils.logger import log_stage


def delivery_for(ingestion_id: str, tracker: VersionTracker) -> Delivery:
    """The Delivery for one released attempt. Refuses anything that was not released."""
    stored = tracker.record(ingestion_id)
    representation = tracker.representation_for(ingestion_id)
    if stored is None or not stored[1] or representation is None:
        raise ValueError("this attempt was not released, so it has no Delivery")
    document = stored[0]
    delivery = Delivery(representation=representation, document=document)   # checks the binding again
    log_stage(trace_id=document.trace_id, ingestion_id=document.ingestion_id, document_id=document.document_id,
              document_version=document.document_version, representation_id=representation.representation_id,
              stage="handoff", status="delivered")
    return delivery


def redeliver(representation_id: str, tracker: VersionTracker) -> Delivery:
    """The same Delivery again, byte for byte, for B to retry after a timeout or a failure.

    Only the current representation of a document can be sent again; a superseded one is refused.
    """
    representation = tracker.representation(representation_id)
    if representation is None:
        raise ValueError("unknown representation")
    if not tracker.is_current(representation_id):
        raise ValueError("this representation was superseded; send the current one instead")
    return delivery_for(representation.ingestion_id, tracker)


def _notice(result: HeldRecord | OutcomeRecord, tracker: VersionTracker) -> IntakeNotice:
    if isinstance(result, HeldRecord):
        notice = IntakeNotice(
            ingestion_id=result.ingestion_id, trace_id=result.trace_id, tenant_id=_tenant(result, tracker),
            document_id=result.document_id, document_version=result.document_version, status="held",
            failed_pages=list(result.failed_pages),
            warning_codes=sorted({WarningCode(c) for c in result.warning_codes}, key=lambda c: c.value))
    else:
        existing = None
        if result.error_code is ErrorCode.DUPLICATE_DOCUMENT and result.existing:
            previous = tracker.latest_representation(result.existing.document_id, result.existing.document_version)
            existing = previous.representation_id if previous else None
        notice = IntakeNotice(
            ingestion_id=result.ingestion_id, trace_id=result.trace_id, tenant_id=result.tenant_id,
            document_id=result.document_id, document_version=result.document_version,
            status=result.processing_status, error_code=result.error_code, retryable=result.retryable,
            failed_pages=list(result.failed_pages), existing_representation_id=existing)
    log_stage(trace_id=notice.trace_id, ingestion_id=notice.ingestion_id, document_id=notice.document_id,
              document_version=notice.document_version, representation_id=notice.existing_representation_id,
              stage="handoff", status=f"notice_{notice.status}",
              error_code=notice.error_code.value if notice.error_code else None)
    return notice


def _tenant(held: HeldRecord, tracker: VersionTracker) -> str | None:
    stored = tracker.record(held.ingestion_id)
    return stored[0].tenant_id if stored else None


def handoff(result, tracker: VersionTracker) -> Delivery | IntakeNotice:
    """Exactly one of the two streams for every result of ingest()."""
    if isinstance(result, NormalizedDocument):
        return delivery_for(result.ingestion_id, tracker)
    if isinstance(result, (HeldRecord, OutcomeRecord)):
        return _notice(result, tracker)
    raise TypeError("handoff takes the result of a complete ingest() run")


def acknowledge(receipt: Receipt | dict, tracker: VersionTracker) -> Receipt:
    """Records B's answer for a Delivery. A timeout is simply a missing receipt: redeliver, never re-ingest."""
    receipt = receipt if isinstance(receipt, Receipt) else Receipt.model_validate(receipt)
    tracker.record_receipt(receipt)
    log_stage(representation_id=receipt.representation_id, stage="receipt", status=receipt.status,
              error_code=receipt.error_code)
    return receipt
