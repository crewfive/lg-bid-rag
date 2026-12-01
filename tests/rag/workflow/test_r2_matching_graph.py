"""그래프 매칭 단계가 기존 match_candidates 계약을 그대로 사용하는지 확인한다."""

from types import SimpleNamespace

import pytest

from agent.agents.matcher.output import MatchDraft, MatchItem
from agent.sources.bid_results import BidResult
from contracts.schemas import Budget, RfpSummary, TextItem
from rag.workflow.graph import _r2_matching
from tests.fixtures import load_fixture_request


def _summary():
    absent = TextItem(text="기재 없음")
    return RfpSummary(scope=TextItem(text="정보시스템 구축"), period=absent, budget=Budget(),
                      staffing=absent, track_record=absent, evaluation=absent, cautions=absent)


def _candidate():
    return {"id": "R2:PAST:000:task_summary", "text": "과거 정보시스템 구축", "score": 0.2,
            "metadata": {"bid_no": "PAST", "bid_ord": "000", "title": "과거 사업",
                         "agency": "과거 기관", "posted_at": 20250101}}


@pytest.mark.parametrize("search_outcome,selected,expected_agent_calls", [
    ("FOUND", True, 1), ("FOUND", False, 1), ("EMPTY", False, 0), ("FAILED", False, 0),
])
def test_existing_matching_keeps_bid_lookup_separate_from_r2(search_outcome, selected, expected_agent_calls):
    request = load_fixture_request("fx_forecast_reissue")
    rows = [BidResult(bid_no="OTHER", name="기존 개찰 공고", org=request.notice.org,
                      posted_at=request.notice.posted_at.date().replace(year=2025),
                      contract="경쟁", outcome="낙찰")]
    source_calls, agent_calls = [], []

    def search(*, before):
        source_calls.append(before)
        return rows

    def match_similar(**kwargs):
        agent_calls.append(kwargs)
        return MatchDraft(similar=[MatchItem(bid_no="PAST", why_similar="과업 유사")] if selected else [])

    deps = SimpleNamespace(bid_source=SimpleNamespace(search=search),
                           runner=SimpleNamespace(match_similar=match_similar),
                           progress=lambda *_: None)
    candidates = [_candidate()] if search_outcome == "FOUND" else []
    state = {"request": request, "rfp_summary": _summary(), "r2_candidates": candidates,
             "retrieval_status": {"r2_candidates": {"outcome": search_outcome}}}

    update = _r2_matching(state, deps)
    matching = update["r2_matching"]

    assert update["workflow_step"] == "r2_matching"
    assert source_calls == [request.notice.posted_at.date()]
    assert matching.results == rows
    assert len(agent_calls) == expected_agent_calls
    if search_outcome == "FOUND":
        assert [c.bid_no for c in agent_calls[0]["candidates"]] == ["PAST"]
        assert matching.candidate_ids == [candidates[0]["id"]]
    else:
        assert matching.candidates == [] and matching.selected_ids == []
    assert matching.selected_ids == ([candidates[0]["id"]] if selected else [])
    assert state["retrieval_status"]["r2_candidates"]["outcome"] == search_outcome


def test_search_empty_and_final_match_empty_have_distinct_state():
    request = load_fixture_request("fx_forecast_reissue")
    deps = SimpleNamespace(bid_source=SimpleNamespace(search=lambda **_: []),
                           runner=SimpleNamespace(match_similar=lambda **_: MatchDraft()),
                           progress=lambda *_: None)
    base = {"request": request, "rfp_summary": _summary()}
    found = {**base, "r2_candidates": [_candidate()],
             "retrieval_status": {"r2_candidates": {"outcome": "FOUND"}}}
    empty = {**base, "r2_candidates": [],
             "retrieval_status": {"r2_candidates": {"outcome": "EMPTY"}}}

    found_result = {**found, **_r2_matching(found, deps)}
    empty_result = {**empty, **_r2_matching(empty, deps)}

    assert found_result["r2_matching"].draft.similar == empty_result["r2_matching"].draft.similar == []
    assert found_result["retrieval_status"]["r2_candidates"]["outcome"] == "FOUND"
    assert empty_result["retrieval_status"]["r2_candidates"]["outcome"] == "EMPTY"
