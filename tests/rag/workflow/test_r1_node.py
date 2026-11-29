"""R1 자격 검색 노드의 호출·상태 계약 (외부 검색 호출 없음)."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from rag.common import RetrievalError
from rag.workflow.r1_node import search_r1_qualification
from rag.workflow.r3_node import r3_query_from_r1
from tests.fixtures import load_fixture_request


FILTERS = {"mode": "EVALUATION", "target_posted_at": 20261129}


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
    assert calls == [((analyze_request.notice.bid_no, analyze_request.notice.bid_ord, FILTERS), {})]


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
    assert result["r1_qualification_pages"] == []
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FAILED", "attempts": 2, "error": error.to_state(), "fallback": None}


def test_nonretryable_error_is_not_retried(analyze_request):
    calls = []
    error = RetrievalError("R1", "config_error", "missing index")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run({"request": analyze_request}, fake)
    assert len(calls) == 1
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FAILED", "attempts": 1, "error": error.to_state(), "fallback": None}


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
    assert status["outcome"] == "FAILED" and status["attempts"] == 0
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
    assert status["outcome"] == "FAILED" and status["attempts"] == 0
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
    pages = [{"text": "  참가자격  "}, {"text": "공동수급 조건"}]
    result = run({"request": analyze_request}, lambda *_args, **_kwargs: pages)
    assert r3_query_from_r1(result) == "참가자격\n공동수급 조건"
