"""Adapters from other components' output into B's input types."""

from .component_a import (
    LoadedDelivery,
    build_receipt,
    from_component_a,
    load_component_a,
    load_delivery,
    receipt_from_ingest,
)

__all__ = [
    "LoadedDelivery",
    "build_receipt",
    "from_component_a",
    "load_component_a",
    "load_delivery",
    "receipt_from_ingest",
]
