"""R2 후보 검색과 선정 공고의 적합도 참고 조회를 위한 독립 노드 함수."""

from collections.abc import Callable
from typing import Any

from rag.common import RetrievalError, validate_filters

from .state import RetrievalStepStatus, WorkflowState


def search_r2_candidates(
    state: WorkflowState, *, query: str, filters: dict[str, Any], agency: str,
    retrieve: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """후보 목록과 검색 상태를 반환하며 앞 단계의 State는 보존한다."""
    def update(candidates: list[dict[str, Any]], status: RetrievalStepStatus) -> dict[str, Any]:
        return {"r2_candidates": candidates,
                "retrieval_status": {**state.get("retrieval_status", {}), "r2_candidates": status}}

    try:
        validate_filters(filters, source="R2")
    except RetrievalError as exc:
        return update([], {"outcome": "FAILED", "attempts": 0,
                           "error": exc.to_state(), "fallback": None})

    if retrieve is None:
        from rag.r2 import retrieve_candidates

        retrieve = retrieve_candidates

    for attempt in (1, 2):
        try:
            candidates = retrieve(query, filters, top_k=5, agency=agency)
            return update(candidates, {"outcome": "FOUND" if candidates else "EMPTY",
                                       "attempts": attempt, "error": None, "fallback": None})
        except RetrievalError as exc:
            if exc.retryable and attempt == 1:
                continue
            return update([], {"outcome": "FAILED", "attempts": attempt,
                               "error": exc.to_state(), "fallback": None})
    raise AssertionError("unreachable")


def get_r2_suitability_references(
    state: WorkflowState, *, selected_notices: list[Any], filters: dict[str, Any],
    reference_path: str, allowed_candidate_ids: list[Any],
    retrieve: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """선정 공고의 검수 상태를 포함한 참고 정보를 원본 그대로 저장한다."""
    def update(references: list[dict[str, Any]], status: RetrievalStepStatus) -> dict[str, Any]:
        return {"r2_suitability_references": references,
                "retrieval_status": {**state.get("retrieval_status", {}),
                                     "r2_suitability_references": status}}

    if not selected_notices:
        return update([], {"outcome": "NOT_RUN", "attempts": 0,
                           "error": None, "fallback": None})

    try:
        validate_filters(filters, source="R2")
    except RetrievalError as exc:
        return update([], {"outcome": "FAILED", "attempts": 0,
                           "error": exc.to_state(), "fallback": None})

    if retrieve is None:
        from rag.r2 import get_suitability_references

        retrieve = get_suitability_references

    for attempt in (1, 2):
        try:
            references = retrieve(selected_notices, filters, reference_path=reference_path,
                                  allowed_candidate_ids=allowed_candidate_ids)
            return update(references, {"outcome": "FOUND" if references else "EMPTY",
                                       "attempts": attempt, "error": None, "fallback": None})
        except RetrievalError as exc:
            if exc.retryable and attempt == 1:
                continue
            return update([], {"outcome": "FAILED", "attempts": attempt,
                               "error": exc.to_state(), "fallback": None})
    raise AssertionError("unreachable")
