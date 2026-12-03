"""독립 R1·R3 노드 사이의 State 전달 계약 (외부 검색 없음)."""

from copy import deepcopy

import pytest

from rag.common import RetrievalError
from rag.workflow.r1_node import search_r1_qualification
from rag.workflow.r3_node import search_r3
from tests.fixtures import load_fixture_request


PAGES = [
    {"file_id": "f1", "page": 2, "text": "  참가자격 조항  ", "query_ids": ["Q1"]},
    {"file_id": "f2", "page": 1, "text": "공동수급 조건", "query_ids": ["Q5"]},
]
HITS = [{"id": "case-1", "text": "과거 선례", "score": 0.7,
         "metadata": {"case_ready": False, "reference_status": "unreviewed",
                      "evidence_verified": False}}]


def handoff(r1_fake, r3_fake, *, r1_filters=None, r3_filters=None):
    """LangGraph의 순차 State 갱신을 두 독립 함수의 반환값으로 재현한다."""
    current = {"request": load_fixture_request("fx_forecast_reissue")}
    r1_filters = r1_filters or {"mode": "EVALUATION", "target_posted_at": 20261129}
    r3_filters = r3_filters or {**r1_filters, "target_business_group_id": "BG-1"}
    current.update(search_r1_qualification(current, filters=r1_filters, retrieve=r1_fake))
    current.update(search_r3(current, filters=r3_filters, reference_path="r3-references.json",
                             retrieve=r3_fake))
    return current


def test_r1_success_feeds_r3_query_and_preserves_both_results():
    pages_before, hits_before = deepcopy(PAGES), deepcopy(HITS)
    seen = []

    def r3_fake(query, filters, **kwargs):
        seen.append((query, filters, kwargs))
        return HITS

    result = handoff(lambda *_args, **_kw: PAGES, r3_fake)
    assert seen == [("공동수급 조건",
                     {"mode": "EVALUATION", "target_posted_at": 20261129,
                      "target_business_group_id": "BG-1"},
                     {"top_k": 5, "reference_path": "r3-references.json"})]
    assert result["r1_qualification_pages"] is PAGES and PAGES == pages_before
    assert result["r3_hits"] == HITS == hits_before
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"]["outcome"] == "FOUND"


def test_r1_empty_skips_r3():
    def forbidden(*_args, **_kwargs):
        raise AssertionError("R3 search must not run")

    result = handoff(lambda *_args, **_kw: [], forbidden)
    assert result["r1_qualification_pages"] == result["r3_hits"] == []
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "EMPTY"
    assert result["retrieval_status"]["r3"] == {
        "outcome": "NOT_RUN", "attempts": 0, "error": None, "fallback": None,
        "reason": "r1_qualification_empty"}


def test_r1_failure_selects_fallback_and_skips_r3():
    error = RetrievalError("R1", "config_error", "index unavailable")

    def r1_fake(*_args, **_kw):
        raise error

    def forbidden(*_args, **_kwargs):
        raise AssertionError("R3 search must not run")

    result = handoff(r1_fake, forbidden)
    assert result["r1_qualification_pages"] is None
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r1_qualification"] == {
        "outcome": "FALLBACK", "attempts": 1, "error": error.to_state(), "fallback": None}
    assert result["retrieval_status"]["r3"]["outcome"] == "NOT_RUN"
    assert result["retrieval_status"]["r3"]["reason"] == "r1_qualification_failed"


def test_r3_empty_keeps_r1_pages_and_status():
    result = handoff(lambda *_args, **_kw: PAGES, lambda *_args, **_kwargs: [])
    assert result["r1_qualification_pages"] is PAGES
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"] == {
        "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}


def test_r3_failure_keeps_r1_pages_and_status():
    error = RetrievalError("R3", "config_error", "references unavailable")

    def r3_fake(*_args, **_kwargs):
        raise error

    result = handoff(lambda *_args, **_kw: PAGES, r3_fake)
    assert result["r1_qualification_pages"] is PAGES
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"] == {
        "outcome": "FAILED", "attempts": 1, "error": error.to_state(), "fallback": None}


@pytest.mark.parametrize("mode", ["EVALUATION", "OPERATION"])
def test_each_retriever_receives_its_filter_contract(mode):
    r1_filters = {"mode": mode, "target_posted_at": 20261129}
    r3_filters = {**r1_filters, **({"target_business_group_id": "BG-1"}
                                 if mode == "EVALUATION" else {})}
    calls = []

    def r1_fake(bid_no, bid_ord, filters, *, docs):
        calls.append(("R1", bid_no, bid_ord, filters))
        return PAGES

    def r3_fake(query, filters, *, top_k, reference_path):
        calls.append(("R3", query, filters, top_k, reference_path))
        return HITS

    result = handoff(r1_fake, r3_fake, r1_filters=r1_filters, r3_filters=r3_filters)
    request = result["request"]
    assert calls == [
        ("R1", request.notice.bid_no, request.notice.bid_ord, r1_filters),
        ("R3", "공동수급 조건", r3_filters, 5, "r3-references.json"),
    ]
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"]["outcome"] == "FOUND"
