"""In-process adapter for the team's optional c_retrieval package."""

from importlib import import_module

from .contracts import Context, HarnessError
from .controller import Retrieval, safe_retrieval_code


class ComponentC:
    def __init__(self, kb: object, max_chunks: int = 30):
        if type(max_chunks) is not int or max_chunks < 1:
            raise HarnessError("INVALID_CHUNK_LIMIT")
        self.api = import_module("c_retrieval")
        self.kb = kb
        self.max_chunks = max_chunks

    def retrieve(self, context: Context) -> Retrieval:
        if context.controls is None:
            raise HarnessError("MISSING_CONTROLS")
        context.controls.check()
        api = self.api
        identity = context.identity
        refinement = None
        if context.attempt > 1:
            refinement = api.Refinement(
                attempt=context.attempt - 1,
                missing_information=context.missing,
                seen_chunk_ids=frozenset(context.seen),
            )
        request = api.RetrievalRequest(
            request_id=context.run.run_id,
            trace_id=context.run.trace_id,
            query=context.request.query,
            identity=api.Identity(
                user_id=identity.user_id,
                tenant_id=identity.tenant_id,
                subjects=identity.subjects,
            ),
            budget=api.Budget(
                deadline_ms=context.controls.ledger.remaining_ms(),
                max_chunks=self.max_chunks,
            ),
            refinement=refinement,
        )
        result = api.retrieve(request, self.kb)
        context.controls.check()
        if (
            result.query_id != request.request_id
            or result.original_query != request.query
            or result.status not in ("completed", "empty", "exhausted", "error")
            or len(result.results) > self.max_chunks
        ):
            raise HarnessError("INVALID_RETRIEVAL")
        if result.status == "error":
            error = result.error
            if error is None or result.results or type(error.retryable) is not bool:
                raise HarnessError("INVALID_RETRIEVAL")
            code = safe_retrieval_code(error.code)
            return Retrieval("error", error_code=code, retryable=error.retryable)
        if result.error is not None or (
            result.status != "completed" and result.results
        ):
            raise HarnessError("INVALID_RETRIEVAL")
        if result.status != "completed":
            return Retrieval(result.status)
        refs = tuple(item.chunk_id for item in result.results)
        if (
            not refs
            or any(not isinstance(ref, str) or not ref.strip() for ref in refs)
            or len(set(refs)) != len(refs)
        ):
            raise HarnessError("INVALID_REFERENCES")
        return Retrieval("completed", refs, result)
