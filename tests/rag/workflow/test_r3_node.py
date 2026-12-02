"""R3 독립 노드의 검색 결과 및 실패 상태 (외부 검색 호출 없음)."""

from copy import deepcopy

import pytest

from rag.common import RetrievalError
from rag.workflow.r3_node import r3_queries_from_r1, search_r3


FILTERS = {"mode": "EVALUATION", "target_posted_at": 20261129,
           "target_business_group_id": "BG-1"}
PAGES = [{"text": "  참가자격 첫째  ", "query_ids": ["Q2"]},
         {"text": None}, {"text": "둘째", "query_ids": ["Q2"]}]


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
    assert result["r3_hits"] == hits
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
        "outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None,
        "reason": "no_usable_r3_query"}


@pytest.mark.parametrize("r1_status,reason", [
    ({"r1_index": {"outcome": "FAILED"}, "r1_qualification": {"outcome": "FALLBACK"}},
     "r1_index_failed"),
    ({"r1_qualification": {"outcome": "FALLBACK"}}, "r1_qualification_failed"),
    ({"r1_qualification": {"outcome": "EMPTY"}}, "r1_qualification_empty"),
    ({"r1_qualification": {"outcome": "FOUND"}}, "no_usable_r3_query"),
])
def test_not_run_reason_uses_existing_r1_status(r1_status, reason):
    result = run({"r1_qualification_pages": [], "retrieval_status": r1_status},
                 lambda *_a, **_kw: pytest.fail("R3 must not search"))
    assert result["r3_hits"] == []
    assert result["r3_condition_status"] == result["r3_query_status"] == {}
    assert result["retrieval_status"]["r3"] == {
        "outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None,
        "reason": reason}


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
    error = RetrievalError("R3", "rate_limit", "still unavailable", TimeoutError("upstream"))

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise error

    result = run(state(), fake)
    assert len(calls) == 2
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r3"] == {
        "outcome": "FAILED", "attempts": 2, "error": error.to_state(), "fallback": None}
    assert result["retrieval_status"]["r3"]["error"]["cause"] == "TimeoutError: upstream"
    assert len(result["r3_query_status"]["Q2"][0]["errors"]) == 2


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
    assert result["r3_hits"] == hits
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


def test_queries_exclude_q1_skip_blank_and_preserve_r1_order():
    pages = [
        {"text": "  첫 문장  ", "query_ids": ["Q1", "Q3", "Q2"]},
        {"text": "둘째", "query_ids": ["Q2"]},
        {"text": "  ", "query_ids": ["Q4"]},
        {"text": "셋째", "query_ids": ["Q3", "Q6"]},
    ]
    assert r3_queries_from_r1({"r1_qualification_pages": pages}) == {
        "Q2": "첫 문장\n둘째", "Q3": "첫 문장\n셋째", "Q6": "셋째"}


def test_interleave_deduplicates_and_caps_at_five():
    pages = [{"text": q, "query_ids": [q]} for q in ("Q2", "Q3", "Q4")]
    calls = []

    def fake(query, _filters, **kw):
        calls.append((query, kw))
        ids = {"Q2": ["a", "b", "c", "d", "e"],
               "Q3": ["a", "f", "g", "h", "i"],
               "Q4": ["j", "k", "l", "m", "n"]}[query]
        return [{"id": identifier, "text": query, "score": 1.0, "metadata": {}} for identifier in ids]

    result = run({"r1_qualification_pages": pages}, fake)
    assert calls == [(q, {"top_k": 5, "reference_path": "references.json"}) for q in ("Q2", "Q3", "Q4")]
    assert [h["id"] for h in result["r3_hits"]] == ["a", "j", "b", "f", "k"]
    assert result["r3_hits"][0]["text"] == "Q2"  # 최초 검색 결과를 그대로 사용
    assert result["retrieval_status"]["r3"]["attempts"] == 3


def test_retry_is_per_condition_and_partial_failure_keeps_hits():
    pages = [{"text": q, "query_ids": [q]} for q in ("Q2", "Q3", "Q4")]
    calls = []
    timeout = RetrievalError("R3", "timeout", "temporary")
    broken = RetrievalError("R3", "config_error", "unavailable")

    def fake(query, *_args, **_kw):
        calls.append(query)
        if query == "Q2" and calls.count(query) == 1:
            raise timeout
        if query == "Q3":
            raise broken
        return [{"id": query, "text": query, "score": 1, "metadata": {}}]

    result = run({"r1_qualification_pages": pages}, fake)
    assert calls == ["Q2", "Q2", "Q3", "Q4"]
    assert [h["id"] for h in result["r3_hits"]] == ["Q2", "Q4"]
    assert result["retrieval_status"]["r3"] == {
        "outcome": "FOUND", "attempts": 4, "error": None, "fallback": None}
    assert result["r3_condition_status"]["Q2"]["attempts"] == 2
    assert result["r3_condition_status"]["Q3"]["error"] == broken.to_state()


def test_partial_failure_without_hits_is_failed_and_keeps_existing_error_shape():
    pages = [{"text": "대기업", "query_ids": ["Q2"]}, {"text": "중소기업", "query_ids": ["Q3"]}]
    error = RetrievalError("R3", "config_error", "embedding input too long")

    def fake(query, *_args, **_kw):
        if query == "대기업":
            raise error
        return []

    result = run({"r1_qualification_pages": pages}, fake)
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r3"] == {
        "outcome": "FAILED", "attempts": 2, "error": error.to_state(), "fallback": None}
    assert result["r3_condition_status"]["Q2"]["outcome"] == "FAILED"
    assert result["r3_condition_status"]["Q3"]["outcome"] == "EMPTY"


def test_all_empty_is_distinct_from_all_failed():
    pages = [{"text": q, "query_ids": [q]} for q in ("Q2", "Q3")]
    empty = run({"r1_qualification_pages": pages}, lambda *_a, **_kw: [])
    error = RetrievalError("R3", "rate_limit", "unavailable")

    def fail(*_a, **_kw):
        raise error

    failed = run({"r1_qualification_pages": pages}, fail)
    assert empty["retrieval_status"]["r3"]["outcome"] == "EMPTY"
    assert failed["retrieval_status"]["r3"]["outcome"] == "FAILED"
    assert failed["retrieval_status"]["r3"]["attempts"] == 4
    assert failed["retrieval_status"]["r3"]["error"] == error.to_state()


def test_prior_condition_status_is_replaced_even_when_no_query():
    prior = {"Q2": {"outcome": "FAILED", "attempts": 1, "error": {}, "fallback": None}}
    result = run({"r1_qualification_pages": [{"text": "Q1만", "query_ids": ["Q1"]}],
                  "r3_condition_status": prior}, lambda *_a, **_kw: pytest.fail("must not search"))
    assert result["r3_condition_status"] == {}
    assert result["retrieval_status"]["r3"]["outcome"] == "NOT_RUN"
    assert result["retrieval_status"]["r3"]["reason"] == "no_usable_r3_query"
    assert prior["Q2"]["outcome"] == "FAILED"
