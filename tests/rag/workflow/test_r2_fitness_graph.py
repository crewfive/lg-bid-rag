"""R2 참고 조회와 기존 적합도 함수의 그래프 입출력 계약."""

from types import SimpleNamespace

import pytest

from agent.agents.matcher.output import MatchDraft, MatchItem
from agent.flow.flow import Matching
from contracts.schemas import Budget, Fitness, FitnessOpinion, Question, RfpSummary, TextItem
from rag.common import RetrievalError
from rag.workflow.graph import _fitness, _r2_references
from tests.fixtures import load_fixture_request


def state_with_match(selected=True):
    request = load_fixture_request("fx_forecast_reissue")
    absent = TextItem(text="기재 없음")
    summary = RfpSummary(scope=TextItem(text="시스템 구축"), period=absent, budget=Budget(),
                         staffing=absent, track_record=absent, evaluation=absent, cautions=absent)
    matching = Matching(
        draft=MatchDraft(similar=[MatchItem(bid_no="PAST", why_similar="과업 유사")] if selected else []),
        results=[], candidates=[], r2_ids={"PAST": "R2:PAST:000:task_summary"})
    return {"request": request, "documents": [], "eligibility": {"overall": "ELIGIBLE"},
            "rfp_summary": summary, "r2_matching": matching,
            "questions": [Question(question_id="", question="RFP 근거 확인", source_item="scope")],
            "retrieval_status": {"r2_candidates": {"outcome": "FOUND"}}}


def test_selected_ids_and_allowed_ids_are_passed_to_reference_lookup(monkeypatch):
    state = state_with_match()
    calls = []
    monkeypatch.setattr("rag.workflow.graph.target_filters", lambda **kw: {
        "mode": "EVALUATION", "target_posted_at": 20261129, "target_business_group_id": "BG-1"})
    monkeypatch.setattr("rag.r2.get_suitability_references", lambda *args, **kw: (
        calls.append((args, kw)) or [{"id": "R2:PAST:000:task_summary", "bid_no": "PAST", "fields": []}]))

    update = _r2_references(state, reference_path="references.json")

    assert calls == [((state["r2_matching"].selected_ids, {
        "mode": "EVALUATION", "target_posted_at": 20261129, "target_business_group_id": "BG-1"}), {
        "reference_path": "references.json", "allowed_candidate_ids": state["r2_matching"].candidate_ids})]
    assert update["retrieval_status"]["r2_suitability_references"]["outcome"] == "FOUND"


def test_no_selection_skips_reference_lookup(monkeypatch):
    state = state_with_match(selected=False)
    monkeypatch.setattr("rag.r2.get_suitability_references", lambda *_a, **_kw: pytest.fail("must not retrieve"))
    update = _r2_references(state, reference_path=None)
    assert update["r2_suitability_references"] == []
    assert update["retrieval_status"]["r2_suitability_references"]["outcome"] == "NOT_RUN"


def test_missing_path_with_selection_is_failure_without_guessing_file():
    update = _r2_references(state_with_match(), reference_path=None)
    status = update["retrieval_status"]["r2_suitability_references"]
    assert (status["outcome"], status["attempts"], status["error"]["reason"]) == (
        "FAILED", 0, "config_error")


@pytest.mark.parametrize("case,outcome,attempts", [
    ("empty", "EMPTY", 1), ("failed", "FAILED", 1),
    ("retry_failed", "FAILED", 2), ("retry_success", "FOUND", 2),
])
def test_reference_outcomes_and_fitness_continues(monkeypatch, case, outcome, attempts):
    state = state_with_match()
    calls, passed = [], []
    refs = [{"id": "R2:PAST:000:task_summary", "bid_no": "PAST", "fields": []}]

    def retrieve(*_args, **_kw):
        calls.append(1)
        if case == "failed":
            raise RetrievalError("R2", "config_error", "missing reference")
        if case == "retry_failed" or (case == "retry_success" and len(calls) == 1):
            raise RetrievalError("R2", "timeout", "temporary")
        return [] if case == "empty" else refs

    def review(*args, **kw):
        passed.append((args, kw))
        return Fitness(opinion=FitnessOpinion.HIGH, opinion_summary="검토 가능"), [
            Question(question_id="", question="적합도 근거 확인", source_item="fitness")]

    monkeypatch.setattr("rag.r2.get_suitability_references", retrieve)
    monkeypatch.setattr("rag.workflow.graph.review_fitness", review)
    monkeypatch.setattr("rag.workflow.graph.target_filters", lambda **kw: {
        "mode": "EVALUATION", "target_posted_at": 20261129, "target_business_group_id": "BG-1"})
    deps = SimpleNamespace(progress=lambda *_: None)
    state.update(_r2_references(state, reference_path="references.json"))
    result = _fitness(state, deps)

    assert len(calls) == attempts
    assert state["retrieval_status"]["r2_suitability_references"]["outcome"] == outcome
    assert passed[0][0][8] is state["r2_matching"]
    assert passed[0][1]["suitability_refs"] == ([] if outcome == "EMPTY" else refs if outcome == "FOUND" else None)
    assert result["fitness"].opinion is FitnessOpinion.HIGH
    assert [q.question_id for q in result["questions"]] == ["q1", "q2"]
    assert [q.question for q in result["questions"]] == ["RFP 근거 확인", "적합도 근거 확인"]
    assert result["status"] == "DONE" and result["workflow_step"] == "fitness"
