"""현재 공고의 R1 자격 근거를 조회하는 독립 노드 함수."""

from collections.abc import Callable
from typing import Any

from contracts.schemas import AnalyzeRequest
from rag.common import RetrievalError
from rag.r1.search import _validate_filters

from .state import RetrievalStepStatus, WorkflowState


def search_r1_qualification(
    state: WorkflowState, *, filters: dict[str, Any],
    retrieve: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """R1 결과와 시도 횟수를 기록한다. 색인과 대체 검색은 수행하지 않는다."""
    def update(pages: list[dict[str, Any]], status: RetrievalStepStatus) -> dict[str, Any]:
        return {"r1_qualification_pages": pages,
                "retrieval_status": {**state.get("retrieval_status", {}), "r1_qualification": status}}

    request = state.get("request")
    notice = request.notice if isinstance(request, AnalyzeRequest) else None
    bid_no = getattr(notice, "bid_no", None)
    bid_ord = getattr(notice, "bid_ord", None)
    if not all(isinstance(value, str) and value.strip() for value in (bid_no, bid_ord)):
        error = RetrievalError("R1", "invalid_filter", "request.notice.bid_no와 bid_ord가 필요합니다")
        return update([], {"outcome": "FAILED", "attempts": 0,
                           "error": error.to_state(), "fallback": None})

    try:
        _validate_filters(filters)
    except RetrievalError as exc:
        return update([], {"outcome": "FAILED", "attempts": 0,
                           "error": exc.to_state(), "fallback": None})

    if retrieve is None:
        from rag.r1 import qualification_evidence

        retrieve = qualification_evidence

    for attempt in (1, 2):
        try:
            pages = retrieve(bid_no, bid_ord, filters)
            return update(pages, {"outcome": "FOUND" if pages else "EMPTY", "attempts": attempt,
                                  "error": None, "fallback": None})
        except RetrievalError as exc:
            if exc.retryable and attempt == 1:
                continue
            return update([], {"outcome": "FAILED", "attempts": attempt,
                               "error": exc.to_state(), "fallback": None})
    raise AssertionError("unreachable")
