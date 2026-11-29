"""R1 자격 근거를 이용한 독립 R3 검색 노드 함수."""

from collections.abc import Callable
from typing import Any

from rag.common import RetrievalError, validate_filters

from .state import RetrievalStepStatus, WorkflowState


def r3_query_from_r1(state: WorkflowState) -> str:
    """문자열 본문이 있는 R1 자격 근거만 순서대로 질의에 포함한다."""
    return "\n".join(
        text.strip()
        for page in state.get("r1_qualification_pages", [])
        if isinstance(page, dict)
        for text in [page.get("text")]
        if isinstance(text, str) and text.strip()
    )


def search_r3(
    state: WorkflowState, *, filters: dict[str, Any], reference_path: str,
    retrieve: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """R3 결과와 단계 상태를 반환하며 기존 검색 상태는 보존한다."""
    def update(hits: list[dict[str, Any]], status: RetrievalStepStatus) -> dict[str, Any]:
        return {"r3_hits": hits, "retrieval_status": {**state.get("retrieval_status", {}), "r3": status}}

    query = r3_query_from_r1(state)
    if not query:
        return update([], {"outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None})

    try:
        validate_filters(filters, source="R3")
    except RetrievalError as exc:
        return update([], {"outcome": "FAILED", "attempts": 0, "error": exc.to_state(), "fallback": None})

    if retrieve is None:
        from rag.r3 import retrieve_for_agent

        retrieve = retrieve_for_agent

    for attempt in (1, 2):
        try:
            hits = retrieve(query, filters, top_k=5, reference_path=reference_path)
            return update(hits, {"outcome": "FOUND" if hits else "EMPTY", "attempts": attempt,
                                 "error": None, "fallback": None})
        except RetrievalError as exc:
            if exc.retryable and attempt == 1:
                continue
            return update([], {"outcome": "FAILED", "attempts": attempt,
                               "error": exc.to_state(), "fallback": None})
    raise AssertionError("unreachable")
