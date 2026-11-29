"""R3 독립 노드의 검색 결과 및 실패 상태 (외부 검색 호출 없음)."""

from copy import deepcopy

import pytest

from rag.common import RetrievalError
from rag.workflow.r3_node import search_r3


FILTERS = {"mode": "EVALUATION", "target_posted_at": 20261129,
           "target_business_group_id": "BG-1"}
PAGES = [{"text": "  참가자격 첫째  "}, {"text": None}, {"text": "둘째"}]


def state(**extra):
    return {"r1_qualification_pages": PAGES, **extra}


def run(current, fake, filters=FILTERS):
    return search_r3(current, filters=filters, reference_path="references.json", retrieve=fake)


def test_found_passes_query_filters_and_reference_path():
    calls = []
    hits = [{"id": "case-1", "text": "선례", "score": 0.7, "metadata": {"case_ready": True}}]

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return hits

    result = run(state(), fake)
    assert result["r3_hits"] is hits
    assert result["retrieval_status"]["r3"] == {
        "outcome": "FOUND", "attempts": 1, "error": None, "fallback": None}
    assert calls == [(("참가자격 첫째\n둘째", FILTERS),
                      {"top_k": 5, "reference_path": "references.json"})]


def test_empty_is_not_failure():
    result = run(state(), lambda *_args, **_kwargs: [])
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r3"] == {
        "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}


@pytest.mark.parametrize("pages", [None, [], [{"text": "  "}, {"text": 42}, {}]])
def test_no_valid_r1_text_skips_search(pages):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("R3 must not be called")

    current = {} if pages is None else {"r1_qualification_pages": pages}
    result = run(current, forbidden)
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r3"] == {
        "outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None}


def test_retryable_error_then_success():
    calls = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RetrievalError("R3", "timeout", "temporary")
        return [{"id": "case-1"}]

    result = run(state(), fake)
    assert len(calls) == 2
    assert result["retrieval_status"]["r3"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"]["attempts"] == 2
    assert result["retrieval_status"]["r3"]["error"] is None


def test_two_retryable_errors_record_last_error():
    calls = []
    error = RetrievalError("R3", "rate_limit", "still unavailable")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run(state(), fake)
    assert len(calls) == 2
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r3"] == {
        "outcome": "FAILED", "attempts": 2, "error": error.to_state(), "fallback": None}


def test_nonretryable_error_is_not_retried():
    calls = []
    error = RetrievalError("R3", "config_error", "reference unavailable")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run(state(), fake)
    assert len(calls) == 1
    assert result["retrieval_status"]["r3"] == {
        "outcome": "FAILED", "attempts": 1, "error": error.to_state(), "fallback": None}


def test_other_retrieval_status_is_preserved():
    previous = {"r1_qualification": {"outcome": "FOUND", "attempts": 1,
                                      "error": None, "fallback": None},
                "r2_candidates": {"outcome": "NOT_RUN", "attempts": 0,
                                  "error": None, "fallback": None}}
    current = state(retrieval_status=previous)
    result = run(current, lambda *_args, **_kwargs: [])
    assert result["retrieval_status"]["r1_qualification"] == previous["r1_qualification"]
    assert result["retrieval_status"]["r2_candidates"] == previous["r2_candidates"]
    assert "r3" not in previous


def test_hit_and_verification_metadata_are_unchanged():
    hits = [{"id": "case-1", "text": "선례", "score": 0.7,
             "metadata": {"case_ready": False, "reference_status": "unreviewed",
                          "evidence_verified": False, "case_missing_fields": ["verdict"]}}]
    before = deepcopy(hits)
    result = run(state(), lambda *_args, **_kwargs: hits)
    assert result["r3_hits"] is hits
    assert result["r3_hits"] == before


@pytest.mark.parametrize("filters", [
    {"mode": "EVALUATION", "target_business_group_id": "BG-1"},
    {"mode": "EVALUATION", "target_posted_at": 20261129},
    {"mode": "EVALUATION", "target_posted_at": "20261129", "target_business_group_id": "BG-1"},
])
def test_missing_or_invalid_evaluation_filter_blocks_search(filters):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("R3 must not be called")

    result = run(state(), forbidden, filters)
    status = result["retrieval_status"]["r3"]
    assert status["outcome"] == "FAILED" and status["attempts"] == 0
    assert status["error"]["reason"] == "invalid_filter"
    assert status["fallback"] is None and result["r3_hits"] == []
