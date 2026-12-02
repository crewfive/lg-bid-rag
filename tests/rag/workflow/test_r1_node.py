"""R1 자격 검색 노드의 호출·상태 계약 (외부 검색 호출 없음)."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from contracts.schemas import AttachmentKind
from rag.common import RetrievalError
from rag.workflow.r1_node import search_r1_qualification, search_r1_rfp
from rag.workflow.r3_node import r3_queries_from_r1
from tests.fixtures import load_fixture_request


FILTERS = {"mode": "EVALUATION", "target_posted_at": 20261129}


@pytest.mark.parametrize("text,outcome", [("RFP 조항", "FOUND"), ("", "EMPTY")])
def test_rfp_search_reuses_documents_and_preserves_status(analyze_request, text, outcome):
    docs = [SimpleNamespace(kind=AttachmentKind.NOTICE_DOC)]
    previous = {"r1_index": {"outcome": "FOUND", "attempts": 1, "error": None, "fallback": None},
                "r3": {"outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}
    calls = []

    def retrieve(*args, **kwargs):
        calls.append((args, kwargs))
        return text

    result = search_r1_rfp({"request": analyze_request, "documents": docs,
                            "retrieval_status": previous}, filters=FILTERS, retrieve=retrieve)
    assert result["r1_rfp_text"] == text
    assert result["retrieval_status"]["r1_rfp"] == {
        "outcome": outcome, "attempts": 1, "error": None, "fallback": None}
    assert result["retrieval_status"]["r1_index"] == previous["r1_index"]
    assert result["retrieval_status"]["r3"] == previous["r3"]
    assert calls == [((analyze_request.notice.bid_no, analyze_request.notice.bid_ord, FILTERS),
                      {"docs": docs})]


@pytest.mark.parametrize("reason,attempts", [("timeout", 2), ("config_error", 1)])
def test_rfp_search_final_failure(analyze_request, reason, attempts):
    error = RetrievalError("R1", reason, "unavailable")
    calls = []

    def retrieve(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = search_r1_rfp({"request": analyze_request, "documents": []},
                           filters=FILTERS, retrieve=retrieve)
    assert len(calls) == attempts
    assert result["r1_rfp_text"] is None
    assert result["retrieval_status"]["r1_rfp"] == {
        "outcome": "FALLBACK", "attempts": attempts, "error": error.to_state(), "fallback": None}


def test_rfp_search_retry_success(analyze_request):
    calls = []

    def retrieve(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RetrievalError("R1", "rate_limit", "temporary")
        return "RFP 조항"

    result = search_r1_rfp({"request": analyze_request, "documents": []},
                           filters=FILTERS, retrieve=retrieve)
    assert len(calls) == 2
    assert result["r1_rfp_text"] == "RFP 조항"
    assert result["retrieval_status"]["r1_rfp"] == {
        "outcome": "FOUND", "attempts": 2, "error": None, "fallback": None}


@pytest.fixture
def analyze_request():
    return load_fixture_request("fx_forecast_reissue")


def run(state, fake, filters=FILTERS):
    return search_r1_qualification(state, filters=filters, retrieve=fake)


def test_found_preserves_pages_and_calls_retriever(analyze_request):
    pages = [{"file_id": "f1", "file_name": "notice.pdf", "kind": "NOTICE_DOC",
              "page": 2, "text": "자격 조항", "section_path": "1. 참가자격", "query_ids": ["Q1"]}]
    before = deepcopy(pages)
    calls = []

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return pages

    result = run({"request": analyze_request}, fake)
    assert result["r1_qualification_pages"] is pages
    assert pages == before
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FOUND", "attempts": 1, "error": None, "fallback": None}
    assert calls == [((analyze_request.notice.bid_no, analyze_request.notice.bid_ord, FILTERS), {"docs": None})]


def test_empty_is_distinct_from_failure(analyze_request):
    result = run({"request": analyze_request}, lambda *_args, **_kwargs: [])
    assert result["r1_qualification_pages"] == []
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}


def test_retryable_error_then_success(analyze_request):
    calls = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RetrievalError("R1", "timeout", "temporary")
        return [{"text": "자격"}]

    result = run({"request": analyze_request}, fake)
    assert len(calls) == 2
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FOUND", "attempts": 2, "error": None, "fallback": None}


def test_two_retryable_errors_record_final_failure(analyze_request):
    calls = []
    error = RetrievalError("R1", "rate_limit", "unavailable")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run({"request": analyze_request}, fake)
    assert len(calls) == 2
    assert result["r1_qualification_pages"] is None
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FALLBACK", "attempts": 2, "error": error.to_state(), "fallback": None}


def test_nonretryable_error_is_not_retried(analyze_request):
    calls = []
    error = RetrievalError("R1", "config_error", "missing index")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run({"request": analyze_request}, fake)
    assert len(calls) == 1
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FALLBACK", "attempts": 1, "error": error.to_state(), "fallback": None}


@pytest.mark.parametrize("change", [
    lambda req: {},
    lambda req: {"request": req.model_copy(update={"notice": SimpleNamespace(bid_no="", bid_ord="000")})},
    lambda req: {"request": req.model_copy(update={"notice": SimpleNamespace(bid_no="B1", bid_ord=" ")})},
])
def test_missing_request_or_notice_identity_blocks_search(analyze_request, change):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("R1 must not be called")

    result = run(change(analyze_request), forbidden)
    status = result["retrieval_status"]["r1_qualification"]
    assert status["outcome"] == "FALLBACK" and status["attempts"] == 0
    assert status["error"]["reason"] == "invalid_filter"
    assert status["fallback"] is None


@pytest.mark.parametrize("filters", [
    {"mode": "EVALUATION"},
    {"mode": "OPERATION", "target_posted_at": "20261129"},
    {"mode": "INVALID", "target_posted_at": 20261129},
])
def test_invalid_filters_block_search(analyze_request, filters):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("R1 must not be called")

    result = run({"request": analyze_request}, forbidden, filters)
    status = result["retrieval_status"]["r1_qualification"]
    assert status["outcome"] == "FALLBACK" and status["attempts"] == 0
    assert status["error"]["reason"] == "invalid_filter"


def test_other_retrieval_status_is_preserved(analyze_request):
    previous = {"r3": {"outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None},
                "r2_candidates": {"outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}
    result = run({"request": analyze_request, "retrieval_status": previous},
                 lambda *_args, **_kwargs: [])
    assert result["retrieval_status"]["r3"] == previous["r3"]
    assert result["retrieval_status"]["r2_candidates"] == previous["r2_candidates"]
    assert "r1_qualification" not in previous


def test_r1_pages_can_feed_r3_query(analyze_request):
    pages = [{"text": "  참가자격  ", "query_ids": ["Q1"]},
             {"text": "공동수급 조건", "query_ids": ["Q5"]}]
    result = run({"request": analyze_request}, lambda *_args, **_kwargs: pages)
    assert r3_queries_from_r1(result) == {"Q5": "공동수급 조건"}


def test_index_runs_before_search_and_preserves_other_status(analyze_request):
    docs = [object()]
    calls = []
    previous = {"r3": {"outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}
    pages = [{"text": "자격"}]

    def fake_index(*args):
        calls.append(("index", args))
        return {"indexed": {}, "skipped": [], "not_indexed": {}}

    def fake_search(*args, docs):
        calls.append(("search", args, docs))
        return pages

    result = search_r1_qualification(
        {"request": analyze_request, "documents": docs, "retrieval_status": previous},
        filters=FILTERS, index=fake_index, retrieve=fake_search,
    )
    identity = (analyze_request.notice.bid_no, analyze_request.notice.bid_ord)
    assert calls == [("index", (*identity, docs)), ("search", (*identity, FILTERS), docs)]
    assert result["r1_qualification_pages"] is pages
    assert result["retrieval_status"]["r1_index"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"] == previous["r3"]
    assert "r1_index" not in previous


def test_index_success_then_empty_search(analyze_request):
    calls = []
    result = search_r1_qualification(
        {"request": analyze_request, "documents": []}, filters=FILTERS,
        index=lambda *_: calls.append("index") or {},
        retrieve=lambda *_, **_kw: calls.append("search") or [],
    )
    assert calls == ["index", "search"]
    assert result["r1_qualification_pages"] == []
    assert result["retrieval_status"]["r1_index"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}


@pytest.mark.parametrize("reason,expected_attempts", [("timeout", 2), ("config_error", 1)])
def test_index_failure_stops_search(analyze_request, reason, expected_attempts):
    calls = []
    error = RetrievalError("R1", reason, "index unavailable")

    def fake_index(*_):
        calls.append("index")
        raise error

    result = search_r1_qualification(
        {"request": analyze_request, "documents": []}, filters=FILTERS,
        index=fake_index, retrieve=lambda *_, **_kw: pytest.fail("search must not run"),
    )
    assert calls == ["index"] * expected_attempts
    assert result["retrieval_status"]["r1_index"] == {
        "outcome": "FAILED", "attempts": expected_attempts,
        "error": error.to_state(), "fallback": None}
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FALLBACK", "attempts": 0, "error": error.to_state(), "fallback": None}
    assert result["r1_qualification_pages"] is None


def test_retryable_index_error_then_search_succeeds(analyze_request):
    calls = []

    def fake_index(*_):
        calls.append("index")
        if calls.count("index") == 1:
            raise RetrievalError("R1", "rate_limit", "temporary")
        return {}

    result = search_r1_qualification(
        {"request": analyze_request, "documents": []}, filters=FILTERS,
        index=fake_index, retrieve=lambda *_, **_kw: calls.append("search") or [{"text": "자격"}],
    )
    assert calls == ["index", "index", "search"]
    assert result["retrieval_status"]["r1_index"]["attempts"] == 2
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"


def test_index_success_search_failure_keeps_distinct_status(analyze_request):
    error = RetrievalError("R1", "config_error", "search unavailable")

    def fail_search(*_, **_kw):
        raise error

    result = search_r1_qualification(
        {"request": analyze_request, "documents": []}, filters=FILTERS,
        index=lambda *_: {}, retrieve=fail_search,
    )
    assert result["retrieval_status"]["r1_index"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FALLBACK"


def test_rfp_search_is_not_run_after_index_failure(analyze_request, caplog):
    error = RetrievalError("R1", "config_error", "index unavailable").to_state()
    previous = {"r1_index": {"outcome": "FAILED", "attempts": 1, "error": error, "fallback": None}}
    with caplog.at_level("WARNING", logger="rag.workflow.r1_node"):
        result = search_r1_rfp(
            {"request": analyze_request, "documents": [], "retrieval_status": previous}, filters=FILTERS,
            retrieve=lambda *_, **_kw: pytest.fail("search must not run"))
    assert result["r1_rfp_text"] is None
    assert result["retrieval_status"] == {**previous, "r1_rfp": {
        "outcome": "FALLBACK", "attempts": 0, "error": error, "fallback": None}}
    assert "R1 검색 실패, 기존 방식 사용" in caplog.text
    assert "색인 실패" in caplog.text and "index unavailable" in caplog.text


def test_rfp_docs_put_rfp_first_and_keep_the_rest_in_order(analyze_request):
    kinds = [AttachmentKind.NOTICE_DOC, AttachmentKind.RFP, AttachmentKind.ETC, AttachmentKind.RFP,
             AttachmentKind.NOTICE_DOC]
    docs = [SimpleNamespace(file_id=f"f{n}", kind=kind) for n, kind in enumerate(kinds, 1)]
    before, seen = list(docs), []
    search_r1_rfp({"request": analyze_request, "documents": docs}, filters=FILTERS,
                  retrieve=lambda *_, docs: seen.extend(d.file_id for d in docs) or "RFP 조항")
    assert seen == ["f2", "f4", "f1", "f3", "f5"]
    assert docs == before


def test_only_fallback_is_logged(analyze_request, caplog):
    def fail(*_, **_kw):
        raise RetrievalError("R1", "config_error", "search unavailable")

    state = {"request": analyze_request, "documents": []}
    with caplog.at_level("WARNING", logger="rag.workflow.r1_node"):
        search_r1_qualification(state, filters=FILTERS, index=lambda *_: {}, retrieve=lambda *_, **_kw: [])
        search_r1_rfp(state, filters=FILTERS, retrieve=lambda *_, **_kw: "")
        assert caplog.records == []  # 정상 0건은 대체가 아니다
        search_r1_qualification(state, filters=FILTERS, index=lambda *_: {}, retrieve=fail)
        search_r1_rfp(state, filters=FILTERS, retrieve=fail)
    messages = [r.getMessage() for r in caplog.records]
    notice = analyze_request.notice
    assert len(messages) == 2
    assert all(f"[{notice.bid_no}/{notice.bid_ord}] R1 검색 실패, 기존 방식 사용" in m
               and "search unavailable" in m and "색인 실패" not in m for m in messages)
