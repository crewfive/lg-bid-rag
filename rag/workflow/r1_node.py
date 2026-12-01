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
    index: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """State에 documents가 있으면 해당 공고를 색인한 뒤 자격 근거를 검색한다."""
    index_status: RetrievalStepStatus | None = None

    def update(pages: list[dict[str, Any]] | None, status: RetrievalStepStatus) -> dict[str, Any]:
        statuses = {**state.get("retrieval_status", {})}
        if index_status is not None:
            statuses["r1_index"] = index_status
        statuses["r1_qualification"] = status
        return {"r1_qualification_pages": pages,
                "retrieval_status": statuses}

    request = state.get("request")
    notice = request.notice if isinstance(request, AnalyzeRequest) else None
    bid_no = getattr(notice, "bid_no", None)
    bid_ord = getattr(notice, "bid_ord", None)
    if not all(isinstance(value, str) and value.strip() for value in (bid_no, bid_ord)):
        error = RetrievalError("R1", "invalid_filter", "request.notice.bid_no와 bid_ord가 필요합니다")
        return update(None, {"outcome": "FALLBACK", "attempts": 0,
                           "error": error.to_state(), "fallback": None})

    try:
        _validate_filters(filters)
    except RetrievalError as exc:
        return update(None, {"outcome": "FALLBACK", "attempts": 0,
                           "error": exc.to_state(), "fallback": None})

    if "documents" in state:
        if index is None:
            from rag.r1 import index_notice

            index = index_notice
        for attempt in (1, 2):
            try:
                index(bid_no, bid_ord, state["documents"])
                index_status = {"outcome": "FOUND", "attempts": attempt,
                                "error": None, "fallback": None}
                break
            except RetrievalError as exc:
                if exc.retryable and attempt == 1:
                    continue
                index_status = {"outcome": "FAILED", "attempts": attempt,
                                "error": exc.to_state(), "fallback": None}
                return update(None, {"outcome": "NOT_RUN", "attempts": 0,
                                   "error": None, "fallback": None})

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
            return update(None, {"outcome": "FALLBACK", "attempts": attempt,
                               "error": exc.to_state(), "fallback": None})
    raise AssertionError("unreachable")


def search_r1_rfp(
    state: WorkflowState, *, filters: dict[str, Any],
    retrieve: Callable[..., str] | None = None,
) -> dict[str, Any]:
    """이미 확보·색인한 공고 문서를 RFP 분석 입력으로 검색한다."""

    def update(text: str | None, status: RetrievalStepStatus) -> dict[str, Any]:
        return {"r1_rfp_text": text,
                "retrieval_status": {**state.get("retrieval_status", {}), "r1_rfp": status}}

    request = state.get("request")
    notice = request.notice if isinstance(request, AnalyzeRequest) else None
    bid_no = getattr(notice, "bid_no", None)
    bid_ord = getattr(notice, "bid_ord", None)
    if not all(isinstance(value, str) and value.strip() for value in (bid_no, bid_ord)):
        error = RetrievalError("R1", "invalid_filter", "request.notice.bid_no와 bid_ord가 필요합니다")
        return update(None, {"outcome": "FAILED", "attempts": 0,
                             "error": error.to_state(), "fallback": None})

    try:
        _validate_filters(filters)
    except RetrievalError as exc:
        return update(None, {"outcome": "FAILED", "attempts": 0,
                             "error": exc.to_state(), "fallback": None})

    if retrieve is None:
        from rag.r1 import rfp_context

        retrieve = rfp_context

    for attempt in (1, 2):
        try:
            text = retrieve(bid_no, bid_ord, filters, docs=state["documents"])
            return update(text, {"outcome": "FOUND" if text else "EMPTY", "attempts": attempt,
                                 "error": None, "fallback": None})
        except RetrievalError as exc:
            if exc.retryable and attempt == 1:
                continue
            return update(None, {"outcome": "FAILED", "attempts": attempt,
                                 "error": exc.to_state(), "fallback": None})
    raise AssertionError("unreachable")
