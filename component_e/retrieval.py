"""In-process adapter for the team's optional c_retrieval package."""

from importlib import import_module

from .contracts import Context, HarnessError, require_canonical_principals
from .controller import Retrieval, safe_retrieval_code


class ComponentC:
    def __init__(
        self,
        kb: object,
        max_chunks: int = 30,
        *,
        canonical_principals: bool = False,
    ):
        if type(max_chunks) is not int or max_chunks < 1:
            raise HarnessError("INVALID_CHUNK_LIMIT")
        self.api = import_module("c_retrieval")
        self.kb = kb
        self.max_chunks = max_chunks
        self.canonical_principals = canonical_principals

    def retrieve(self, context: Context) -> Retrieval:
        if context.controls is None:
            raise HarnessError("MISSING_CONTROLS")
        context.controls.check()
        if len(context.request.query) > 2000:
            raise HarnessError("REQUEST_TOO_LARGE")
        api = self.api
        identity = context.identity
        subjects = (
            require_canonical_principals(identity.subjects)
            if self.canonical_principals
            else identity.subjects
        )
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
                subjects=subjects,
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
        if not result.results:
            raise HarnessError("INVALID_REFERENCES")
        refs = tuple(item.chunk_id for item in result.results)
        keys: list[tuple[str, str, str]] = []
        for item in result.results:
            doc_id = getattr(item, "document_id", None)
            doc_ver = getattr(item, "document_version", None)
            chunk_id = item.chunk_id
            if (
                not isinstance(chunk_id, str)
                or not chunk_id.strip()
                or not isinstance(doc_id, str)
                or not doc_id.strip()
                or not isinstance(doc_ver, str)
                or not doc_ver.strip()
            ):
                raise HarnessError("INVALID_REFERENCES")
            keys.append((doc_id, doc_ver, chunk_id))
        if len(set(keys)) != len(keys):
            raise HarnessError("INVALID_REFERENCES")
        return Retrieval("completed", refs, result, reference_keys=tuple(keys))
