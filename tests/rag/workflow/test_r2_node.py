"""R2 후보 검색 노드의 상태 계약 (외부 검색 호출 없음)."""

from copy import deepcopy

import pytest

from rag.common import RetrievalError
from rag.workflow.r2_node import get_r2_suitability_references, search_r2_candidates


FILTERS = {"mode": "EVALUATION", "target_posted_at": 20261129,
           "target_business_group_id": "BG-1"}
CANDIDATES = [{"id": "notice-1", "text": "유사 공고", "score": None,
               "metadata": {"search_routes": ["same_agency"], "date_unverified": False}}]
REFERENCES = [{"id": "notice-1", "bid_no": "B1", "bid_ord": "000",
               "fields": [{"name": "C1", "value": None, "reason": None,
                           "missing_fields": ["value", "reason"]}],
               "reference_status": "partial", "missing_fields": ["C1:value", "C1:reason"]}]


def run(state, fake, filters=FILTERS):
    return search_r2_candidates(state, query="정보시스템 구축", filters=filters,
                                agency="기관 A", retrieve=fake)


def lookup(state, fake, selected=None, filters=FILTERS):
    return get_r2_suitability_references(
        state, selected_notices=["notice-1"] if selected is None else selected,
        filters=filters, reference_path="references.json",
        allowed_candidate_ids=["notice-1", "notice-2"], retrieve=fake,
    )


def test_found_passes_inputs_and_preserves_candidates():
    calls = []
    before = deepcopy(CANDIDATES)

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return CANDIDATES

    result = run({}, fake)
    assert calls == [(("정보시스템 구축", FILTERS), {"top_k": 5, "agency": "기관 A"})]
    assert result["r2_candidates"] is CANDIDATES and CANDIDATES == before
    assert result["retrieval_status"]["r2_candidates"] == {
        "outcome": "FOUND", "attempts": 1, "error": None, "fallback": None}


def test_empty_is_not_retried():
    calls = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        return []

    result = run({}, fake)
    assert len(calls) == 1 and result["r2_candidates"] == []
    assert result["retrieval_status"]["r2_candidates"] == {
        "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}


def test_retryable_error_then_success():
    calls = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RetrievalError("R2", "timeout", "temporary")
        return CANDIDATES

    result = run({}, fake)
    assert len(calls) == 2 and result["r2_candidates"] is CANDIDATES
    assert result["retrieval_status"]["r2_candidates"] == {
        "outcome": "FOUND", "attempts": 2, "error": None, "fallback": None}


def test_retryable_error_twice_fails():
    calls = []
    error = RetrievalError("R2", "rate_limit", "still unavailable")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run({}, fake)
    assert len(calls) == 2 and result["r2_candidates"] == []
    assert result["retrieval_status"]["r2_candidates"] == {
        "outcome": "FAILED", "attempts": 2, "error": error.to_state(), "fallback": None}


def test_nonretryable_error_fails_once():
    calls = []
    error = RetrievalError("R2", "config_error", "index unavailable")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run({}, fake)
    assert len(calls) == 1 and result["r2_candidates"] == []
    assert result["retrieval_status"]["r2_candidates"] == {
        "outcome": "FAILED", "attempts": 1, "error": error.to_state(), "fallback": None}


def test_prior_r1_r3_state_is_preserved():
    r1_pages = [{"text": "자격"}]
    r3_hits = [{"id": "case-1", "metadata": {"case_ready": False}}]
    prior_status = {"r1_qualification": {"outcome": "FOUND", "attempts": 1,
                                         "error": None, "fallback": None},
                    "r3": {"outcome": "FOUND", "attempts": 1,
                           "error": None, "fallback": None}}
    state = {"r1_qualification_pages": r1_pages, "r3_hits": r3_hits,
             "retrieval_status": prior_status}
    update = run(state, lambda *_args, **_kwargs: [])
    result = {**state, **update}
    assert result["r1_qualification_pages"] is r1_pages
    assert result["r3_hits"] is r3_hits
    assert result["retrieval_status"]["r1_qualification"] == prior_status["r1_qualification"]
    assert result["retrieval_status"]["r3"] == prior_status["r3"]
    assert "r2_candidates" not in prior_status


@pytest.mark.parametrize("filters", [
    {"mode": "EVALUATION", "target_posted_at": 20261129},
    {"mode": "OPERATION"},
])
def test_invalid_filters_block_search(filters):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("R2 must not be called")

    result = run({}, forbidden, filters)
    status = result["retrieval_status"]["r2_candidates"]
    assert result["r2_candidates"] == []
    assert status["outcome"] == "FAILED" and status["attempts"] == 0
    assert status["error"]["reason"] == "invalid_filter"


def test_reference_found_preserves_review_state_and_call_contract():
    calls = []
    before = deepcopy(REFERENCES)

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return REFERENCES

    result = lookup({}, fake)
    assert calls == [((["notice-1"], FILTERS),
                      {"reference_path": "references.json",
                       "allowed_candidate_ids": ["notice-1", "notice-2"]})]
    assert result["r2_suitability_references"] is REFERENCES
    assert REFERENCES == before
    assert result["retrieval_status"]["r2_suitability_references"] == {
        "outcome": "FOUND", "attempts": 1, "error": None, "fallback": None}


def test_reference_empty_is_not_retried():
    calls = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        return []

    result = lookup({}, fake)
    assert len(calls) == 1 and result["r2_suitability_references"] == []
    assert result["retrieval_status"]["r2_suitability_references"] == {
        "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}


def test_reference_retryable_error_then_success():
    calls = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RetrievalError("R2", "timeout", "temporary")
        return REFERENCES

    result = lookup({}, fake)
    assert len(calls) == 2 and result["r2_suitability_references"] is REFERENCES
    assert result["retrieval_status"]["r2_suitability_references"] == {
        "outcome": "FOUND", "attempts": 2, "error": None, "fallback": None}


def test_reference_retryable_error_twice_fails():
    calls = []
    error = RetrievalError("R2", "rate_limit", "still unavailable")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = lookup({}, fake)
    assert len(calls) == 2 and result["r2_suitability_references"] == []
    assert result["retrieval_status"]["r2_suitability_references"] == {
        "outcome": "FAILED", "attempts": 2, "error": error.to_state(), "fallback": None}


def test_reference_nonretryable_error_fails_once():
    calls = []
    error = RetrievalError("R2", "config_error", "reference file unavailable")

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = lookup({}, fake)
    assert len(calls) == 1 and result["r2_suitability_references"] == []
    assert result["retrieval_status"]["r2_suitability_references"] == {
        "outcome": "FAILED", "attempts": 1, "error": error.to_state(), "fallback": None}


def test_no_selected_notices_skips_reference_lookup():
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Reference lookup must not run")

    result = lookup({}, forbidden, selected=[])
    assert result["r2_suitability_references"] == []
    assert result["retrieval_status"]["r2_suitability_references"] == {
        "outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None}


def test_reference_lookup_preserves_prior_results_and_status():
    r1_pages = [{"text": "자격"}]
    r3_hits = [{"id": "case-1"}]
    prior = {"r1_qualification": {"outcome": "FOUND", "attempts": 1,
                                  "error": None, "fallback": None},
             "r3": {"outcome": "FOUND", "attempts": 1, "error": None, "fallback": None},
             "r2_candidates": {"outcome": "FOUND", "attempts": 1,
                               "error": None, "fallback": None}}
    state = {"r1_qualification_pages": r1_pages, "r3_hits": r3_hits,
             "r2_candidates": CANDIDATES, "retrieval_status": prior}
    result = {**state, **lookup(state, lambda *_args, **_kwargs: REFERENCES)}
    assert result["r1_qualification_pages"] is r1_pages
    assert result["r3_hits"] is r3_hits
    assert result["r2_candidates"] is CANDIDATES
    assert all(result["retrieval_status"][key] == value for key, value in prior.items())
    assert "r2_suitability_references" not in prior
