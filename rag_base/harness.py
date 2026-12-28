"""Wire real retrieval, evidence assessment and delivery without choosing providers.

The caller supplies the source registry, requirement planner and support verifier.
These are application decisions. In their absence D cannot establish support.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from uuid import uuid4

from c_retrieval import ComponentBAdapter
from component_d.adapters import from_component_c_dict
from component_d.config import ComponentDConfig
from component_d.contracts import PermissionScope
from component_d.pipeline import assess_with_support_map
from component_d.integration_contract import SupportAnchor
from component_d.stages.evidence_models import QueryAspect, SourceRecord
from component_d.stages.stage6_coverage import BatchSupportVerifier, SupportVerifier
from component_e.assessment import EvidenceMap, MappedAssessor, snapshot_attempt
from component_e.contracts import Context, HarnessError, Identity, Request, Run
from component_e.controller import Retrieval, execute
from component_e.controls import Policy
from component_e.grounding import Judge, Relevance
from component_e.retrieval import ComponentC
from component_e.sources import Resolver
from component_e.store import Store


@dataclass(frozen=True)
class ComponentDAssessor:
    """Translate C results into D assessments and E's explicitly bound sidecar."""

    lookup: Resolver
    registry: Callable[[Context], Mapping[tuple[str, str], SourceRecord]]
    plan: Callable[[Context], Sequence[QueryAspect]]
    verifier: SupportVerifier | BatchSupportVerifier
    config: ComponentDConfig = ComponentDConfig(require_registered_sources=True)
    as_of: Callable[[Context], date] = lambda _: date.today()

    def assess(self, context: Context, hits: Retrieval):
        if hits.upstream is None or not callable(getattr(hits.upstream, "to_dict", None)):
            raise HarnessError("INVALID_RETRIEVAL")
        payload = hits.upstream.to_dict()
        if payload.get("query_id") != context.run.run_id or payload.get("original_query") != context.request.query:
            raise HarnessError("INVALID_RETRIEVAL")
        request = from_component_c_dict(
            payload,
            permission_scope=PermissionScope(
                tenant_id=context.identity.tenant_id, subjects=context.identity.subjects
            ),
            attempt=snapshot_attempt(context.attempt),
        )
        bindings = {}
        for candidate in request.candidates:
            key = (candidate.document_id, candidate.document_version, candidate.chunk_id)
            source = self.lookup(context.identity, candidate.chunk_id)
            if (
                source is not None
                and (source.document, source.version, source.chunk) == key
                and source.tenant == context.identity.tenant_id
                and source.text == candidate.text
                and source.representation_id == candidate.representation_id
            ):
                binding = source.citation().binding
                if binding:
                    bindings[key] = binding
        aspects = tuple(self.plan(context))
        if not aspects:
            raise HarnessError("INVALID_REQUIREMENT")
        envelope, sidecar = assess_with_support_map(
            request,
            self.config,
            assessment_id=uuid4().hex,
            support_attempt=context.attempt,
            bindings=bindings,
            source_registry=self.registry(context),
            query_requirements=aspects,
            support_verifier=self.verifier,
            as_of=self.as_of(context),
        )
        if sidecar:
            # D's sidecar does not carry the current registry's policy metadata.
            # Bind the delivered citation to the independently resolved source.
            requirements = []
            for requirement in sidecar.requirements:
                citations = []
                for citation in requirement.citations:
                    source = self.lookup(context.identity, citation.chunk_id)
                    if source is None or (source.document, source.version, source.chunk) != (
                        citation.document_id, citation.document_version, citation.chunk_id
                    ):
                        raise HarnessError("SOURCE_UNAVAILABLE")
                    ref = source.citation(citation.start, citation.end)
                    if (ref.digest, ref.representation_id, ref.binding) != (
                        citation.digest, citation.representation_id, citation.binding
                    ):
                        raise HarnessError("STALE_REPRESENTATION")
                    citations.append(citation.model_copy(update={
                        "cell": ref.cell, "source_type": ref.source_type,
                        "anchors": tuple(SupportAnchor.model_validate(asdict(a)) for a in ref.anchors),
                        "page_label": ref.page_label, "span_digest": ref.span_digest,
                        "authorization_revision": ref.authorization_revision,
                        "policy_version": ref.policy_version,
                    }))
                requirements.append(requirement.model_copy(update={"citations": tuple(citations)}))
            sidecar = sidecar.model_copy(update={"requirements": tuple(requirements)})
        mapping = EvidenceMap.from_wire(sidecar.model_dump(mode="json")) if sidecar else None
        return envelope.model_dump(mode="json"), mapping


@dataclass(frozen=True)
class BaseHarness:
    """Run the existing E controller with real C retrieval and D assessment."""

    store: Store
    retrieval: ComponentC
    assessment: ComponentDAssessor
    judge: Judge
    relevant: Relevance
    policy: Policy = Policy()

    @classmethod
    def from_facade(
        cls, *, facade: object, store: Store, assessment: ComponentDAssessor,
        judge: Judge, relevant: Relevance, max_chunks: int = 30,
        policy: Policy = Policy(),
    ) -> BaseHarness:
        if store.lookup is not assessment.lookup:
            raise ValueError("Store and assessor must use the same source resolver")
        if store.policy != policy:
            raise ValueError("Store and harness must use the same policy")
        return cls(
            store, ComponentC(ComponentBAdapter(facade=facade), max_chunks=max_chunks,
                              canonical_principals=True),
            assessment, judge, relevant, policy,
        )

    def run(self, identity: Identity, request: Request, **options) -> Run:
        return execute(
            self.store, identity, request, self.retrieval,
            MappedAssessor(self.assessment.assess), policy=self.policy,
            rails=self.store.rails, judge=self.judge, relevant=self.relevant, **options,
        )
