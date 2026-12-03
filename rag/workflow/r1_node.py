"""현재 공고의 R1 자격 근거와 RFP 입력을 조회하는 독립 노드 함수 (R1 문서 3-12).

최종 실패하면 결과를 None으로 두고 outcome=FALLBACK을 남긴다. 결과가 None이면 Agent 단계(graph.py)가 인자를 넘기지 않아
원본 방식이 쓰이고, 그때 대체 방식의 이름(fallback)이 기록된다. []와 ""는 정상 0건일 때만 쓴다.
"""

import logging
from collections.abc import Callable
from typing import Any

from contracts.schemas import AnalyzeRequest, AttachmentKind
from rag.common import RetrievalError
from rag.r1.search import _validate_filters

from .state import RetrievalStepStatus, WorkflowState

log = logging.getLogger(__name__)


def prepare_r1_rfp_index(
    state: WorkflowState, *, index: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """RFP 단계 재진입 시 자격 검색 없이 현재 문서의 R1 색인을 준비한다."""
    request = state.get("request")
    notice = request.notice if isinstance(request, AnalyzeRequest) else None
    bid_no = getattr(notice, "bid_no", None)
    bid_ord = getattr(notice, "bid_ord", None)
    if not all(isinstance(value, str) and value.strip() for value in (bid_no, bid_ord)):
        error = RetrievalError("R1", "invalid_filter", "request.notice.bid_no와 bid_ord가 필요합니다")
        status = {"outcome": "FAILED", "attempts": 0, "error": error.to_state(), "fallback": None}
    else:
        if index is None:
            from rag.r1 import index_notice

            index = index_notice
        for attempt in (1, 2):
            try:
                index(bid_no, bid_ord, state["documents"])
                status = {"outcome": "FOUND", "attempts": attempt, "error": None, "fallback": None}
                break
            except RetrievalError as exc:
                if exc.retryable and attempt == 1:
                    continue
                status = {"outcome": "FAILED", "attempts": attempt,
                          "error": exc.to_state(), "fallback": None}
                break
    return {"retrieval_status": {**state.get("retrieval_status", {}), "r1_index": status}}


def _fallback(target: str, bid_no: Any, bid_ord: Any, attempts: int, error: dict[str, Any] | None) -> RetrievalStepStatus:
    """최종 실패 상태를 만들고 WARNING을 남긴다. target: 로그에 적을 대상(색인 실패면 그것도 적는다)."""
    log.warning("[%s/%s] R1 검색 실패, 기존 방식 사용 (%s): %s", bid_no, bid_ord, target, error)
    return {"outcome": "FALLBACK", "attempts": attempts, "error": error, "fallback": None}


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
        return update(None, _fallback("자격 근거", bid_no, bid_ord, 0, error.to_state()))

    try:
        _validate_filters(filters)
    except RetrievalError as exc:
        return update(None, _fallback("자격 근거", bid_no, bid_ord, 0, exc.to_state()))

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
                # 색인이 비었거나 일부만 된 상태라 검색하지 않는다 (RFP 노드도 r1_index를 보고 검색하지 않는다)
                return update(None, _fallback("자격 근거, 색인 실패", bid_no, bid_ord, 0, index_status["error"]))

    if retrieve is None:
        from rag.r1 import qualification_evidence

        retrieve = qualification_evidence

    for attempt in (1, 2):
        try:
            # docs를 넘겨야 검색 범위가 이번 문서로 제한된다 (안 넘기면 평가 모드 누출 위험)
            pages = retrieve(bid_no, bid_ord, filters, docs=state.get("documents"))
            return update(pages, {"outcome": "FOUND" if pages else "EMPTY", "attempts": attempt,
                                  "error": None, "fallback": None})
        except RetrievalError as exc:
            if exc.retryable and attempt == 1:
                continue
            return update(None, _fallback("자격 근거", bid_no, bid_ord, attempt, exc.to_state()))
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
        return update(None, _fallback("RFP 입력", bid_no, bid_ord, 0, error.to_state()))

    index_status = state.get("retrieval_status", {}).get("r1_index")
    if index_status and index_status["outcome"] == "FAILED":
        # 이 상태로 검색하면 긴 문서에서 ""나 일부 파일만 담은 글이 정상 결과로 나와 원본 방식으로 대체되지 않는다
        return update(None, _fallback("RFP 입력, 색인 실패", bid_no, bid_ord, 0, index_status["error"]))

    try:
        _validate_filters(filters)
    except RetrievalError as exc:
        return update(None, _fallback("RFP 입력", bid_no, bid_ord, 0, exc.to_state()))

    if retrieve is None:
        from rag.r1 import rfp_context

        retrieve = rfp_context

    # 원본 Requirements Agent처럼 제안요청서를 앞에 놓는다 (나머지 순서와 State의 documents는 그대로)
    docs = sorted(state["documents"], key=lambda d: 0 if d.kind is AttachmentKind.RFP else 1)
    for attempt in (1, 2):
        try:
            text = retrieve(bid_no, bid_ord, filters, docs=docs)
            return update(text, {"outcome": "FOUND" if text else "EMPTY", "attempts": attempt,
                                 "error": None, "fallback": None})
        except RetrievalError as exc:
            if exc.retryable and attempt == 1:
                continue
            return update(None, _fallback("RFP 입력", bid_no, bid_ord, attempt, exc.to_state()))
    raise AssertionError("unreachable")
