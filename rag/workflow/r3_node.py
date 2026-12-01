"""R1 자격 근거를 이용한 독립 R3 검색 노드 함수."""

from collections.abc import Callable
from typing import Any

from rag.common import RetrievalError, validate_filters

from .state import RetrievalStepStatus, WorkflowState


CONDITIONS = ("Q2", "Q3", "Q4", "Q5", "Q6")
PER_CONDITION = 5
TOTAL_HITS = 10


def r3_queries_from_r1(state: WorkflowState) -> dict[str, str]:
    """R1 결과 순서를 유지해 Q2~Q6별 조항을 묶는다."""
    grouped: dict[str, list[str]] = {q: [] for q in CONDITIONS}
    for page in state.get("r1_qualification_pages") or []:
        if not isinstance(page, dict):
            continue
        content = page.get("text")
        if not isinstance(content, str) or not content.strip():
            continue
        query_ids = page.get("query_ids") or []
        for q in CONDITIONS:
            if q in query_ids:
                grouped[q].append(content.strip())
    return {q: "\n".join(parts) for q, parts in grouped.items() if parts}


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

    def update(hits: list[dict[str, Any]], status: RetrievalStepStatus) -> dict[str, Any]:
        return {"r3_hits": hits, "r3_condition_status": condition_status,
                "retrieval_status": {**state.get("retrieval_status", {}), "r3": status}}

    queries = r3_queries_from_r1(state)
    if not queries:
        return update([], {"outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None})

    try:
        validate_filters(filters, source="R3")
    except RetrievalError as exc:
        return update([], {"outcome": "FAILED", "attempts": 0, "error": exc.to_state(), "fallback": None})

    if retrieve is None:
        from rag.r3 import retrieve_for_agent

        retrieve = retrieve_for_agent

    ranked: list[list[dict[str, Any]]] = []
    attempts = 0
    last_error: dict[str, Any] | None = None
    for q, query in queries.items():
        for attempt in (1, 2):
            attempts += 1
            try:
                hits = retrieve(query, filters, top_k=PER_CONDITION, reference_path=reference_path)
                ranked.append(hits)
                condition_status[q] = {"outcome": "FOUND" if hits else "EMPTY", "attempts": attempt,
                                       "error": None, "fallback": None}
                break
            except RetrievalError as exc:
                if exc.retryable and attempt == 1:
                    continue
                last_error = exc.to_state()
                ranked.append([])
                condition_status[q] = {"outcome": "FAILED", "attempts": attempt,
                                       "error": last_error, "fallback": None}
                break
    merged = interleave_hits(ranked)
    outcome = "FOUND" if merged else "FAILED" if last_error else "EMPTY"
    return update(merged, {"outcome": outcome, "attempts": attempts,
                           "error": last_error if outcome == "FAILED" else None, "fallback": None})
