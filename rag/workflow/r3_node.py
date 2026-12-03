"""R1 자격 근거를 이용한 독립 R3 검색 노드 함수."""

from collections.abc import Callable
from typing import Any

from rag.common import RetrievalError, rrf, validate_filters

from .r3_tokens import embedding_encoding, split_query
from .state import RetrievalStepStatus, WorkflowState


CONDITIONS = ("Q2", "Q3", "Q4", "Q5", "Q6")
PER_CONDITION = 5
TOTAL_HITS = 5


def r3_queries_from_r1(state: WorkflowState) -> dict[str, str]:
    """R1 결과 순서를 유지해 Q2~Q6별 조항을 묶는다."""
    return {q: "\n".join(parts) for q, parts in _pages_by_condition(state).items()}


def _pages_by_condition(state: WorkflowState) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {q: [] for q in CONDITIONS}
    for page in state.get("r1_qualification_pages") or []:
        if isinstance(page, dict) and isinstance(page.get("text"), str) and page["text"].strip():
            for q in CONDITIONS:
                if q in (page.get("query_ids") or []):
                    grouped[q].append(page["text"].strip())
    return {q: parts for q, parts in grouped.items() if parts}


def _not_run_reason(state: WorkflowState) -> str:
    retrieval = state.get("retrieval_status", {})
    if retrieval.get("r1_index", {}).get("outcome") == "FAILED":
        return "r1_index_failed"
    r1_outcome = retrieval.get("r1_qualification", {}).get("outcome")
    if r1_outcome == "FALLBACK":
        return "r1_qualification_failed"
    if r1_outcome == "EMPTY":
        return "r1_qualification_empty"
    return "no_usable_r3_query"


def _merge_condition_hits(ranked: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Fuse chunk ranks; retain the first hit's original payload for each ID."""
    by_id = {hit["id"]: hit for hits in reversed(ranked) for hit in reversed(hits)}
    order = rrf([[hit["id"] for hit in hits] for hits in ranked])
    return [by_id[identifier] for identifier, _ in order[:PER_CONDITION]]


def interleave_hits(ranked: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """조건 순서의 각 순위를 번갈아 보고 최초 ID만 남긴다."""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rank in range(PER_CONDITION):
        for hits in ranked:
            if rank < len(hits) and hits[rank]["id"] not in seen and len(merged) < TOTAL_HITS:
                seen.add(hits[rank]["id"])
                merged.append(hits[rank])
    return merged


def search_r3(
    state: WorkflowState, *, filters: dict[str, Any], reference_path: str,
    retrieve: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """R3 결과와 단계 상태를 반환하며 기존 검색 상태는 보존한다."""
    condition_status: dict[str, RetrievalStepStatus] = {}
    query_status: dict[str, list[dict[str, Any]]] = {}

    def update(hits: list[dict[str, Any]], status: RetrievalStepStatus) -> dict[str, Any]:
        return {"r3_hits": hits, "r3_condition_status": condition_status,
                "r3_query_status": query_status,
                "retrieval_status": {**state.get("retrieval_status", {}), "r3": status}}

    queries = r3_queries_from_r1(state)
    if not queries:
        return update([], {"outcome": "NOT_RUN", "attempts": 0, "error": None,
                           "fallback": None, "reason": _not_run_reason(state)})

    try:
        validate_filters(filters, source="R3")
    except RetrievalError as exc:
        return update([], {"outcome": "FAILED", "attempts": 0, "error": exc.to_state(), "fallback": None})

    if retrieve is None:
        from rag.r3 import retrieve_for_agent

        retrieve = retrieve_for_agent

    try:
        encoding = embedding_encoding()
        pages_by_condition = _pages_by_condition(state)
        chunks_by_condition = {q: split_query(pages_by_condition[q], encoding) for q in queries}
    except Exception as exc:
        error = RetrievalError("R3", "config_error", f"R3 tokenizer unavailable: {exc}", exc).to_state()
        return update([], {"outcome": "FAILED", "attempts": 0, "error": error, "fallback": None})

    ranked: list[list[dict[str, Any]]] = []
    attempts = 0
    last_error: dict[str, Any] | None = None
    for q, chunks in chunks_by_condition.items():
        chunk_hits: list[list[dict[str, Any]]] = []
        query_status[q] = []
        condition_error = None
        condition_attempts = 0
        for query, tokens in chunks:
            errors: list[dict[str, Any]] = []
            for attempt in (1, 2):
                attempts += 1
                condition_attempts += 1
                try:
                    hits = retrieve(query, filters, top_k=PER_CONDITION, reference_path=reference_path)
                    chunk_hits.append(hits)
                    query_status[q].append({"tokens": tokens, "attempts": attempt,
                                            "outcome": "FOUND" if hits else "EMPTY",
                                            "error": None, "errors": errors})
                    break
                except RetrievalError as exc:
                    errors.append(exc.to_state())
                    if exc.retryable and attempt == 1:
                        continue
                    condition_error = last_error = errors[-1]
                    chunk_hits.append([])
                    query_status[q].append({"tokens": tokens, "attempts": attempt,
                                            "outcome": "FAILED", "error": last_error,
                                            "errors": errors})
                    break
        hits = chunk_hits[0] if len(chunks) == 1 else _merge_condition_hits(chunk_hits)
        ranked.append(hits)
        condition_status[q] = {"outcome": "FOUND" if hits else "FAILED" if condition_error else "EMPTY",
                               "attempts": condition_attempts, "error": condition_error, "fallback": None}
    merged = interleave_hits(ranked)
    outcome = "FOUND" if merged else "FAILED" if last_error else "EMPTY"
    return update(merged, {"outcome": outcome, "attempts": attempts,
                           "error": last_error if outcome == "FAILED" else None, "fallback": None})
