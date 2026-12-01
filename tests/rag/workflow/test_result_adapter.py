"""그래프 종료 상태와 기존 결과 조립 입력의 연결 계약."""

from datetime import datetime, timezone

import pytest

from agent.flow.flow import FlowDeps
from contracts.schemas import AgentError, ErrorCode, Eligibility, Stage, Status
from rag.common import RetrievalError
from rag.workflow import build_graph
from rag.workflow.graph import WorkflowNodeError, _at_stage
from rag.workflow.result_adapter import to_review_state
from tests.fakes import fake_for
from tests.helpers import DONE_FID, DONE_SCREEN, load_request, make_agent


@pytest.mark.parametrize("fid,screen,status", [
    ("fx_edufine_pmo", None, Status.EARLY_EXIT),
    ("fx_kimst_maint", None, Status.WAITING_HUMAN),
    (DONE_FID, DONE_SCREEN, Status.DONE),
])
def test_graph_end_state_reuses_existing_result_builder(fid, screen, status, monkeypatch):
    monkeypatch.setattr("rag.workflow.graph.search_r1_qualification", lambda *_a, **_k: {})
    monkeypatch.setattr("rag.workflow.graph.search_r3", lambda *_a, **_k: {})
    monkeypatch.setattr("rag.workflow.graph.search_r1_rfp", lambda *_a, **_k: {})
    monkeypatch.setattr("rag.workflow.graph.search_r2_candidates", lambda *_a, **_k: {
        "r2_candidates": [], "retrieval_status": {"r2_candidates": {"outcome": "EMPTY"}}})
    agent = make_agent(fake_for(fid))
    deps = FlowDeps(runner=agent.runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                    knowledge=agent.knowledge, progress=lambda *_: None)
    out = build_graph(deps, reference_path="unused-in-mock.json").invoke({"request": load_request(fid, screen)})
    review = to_review_state(out)
    result = agent._result(out["request"].request_id, review, datetime.now(timezone.utc), None)

    assert result.status is status
    assert result.stage is (Stage.FITNESS if status is Status.DONE else Stage.ELIGIBILITY)
    assert result.eligibility == Eligibility.model_validate(out["eligibility"])
    assert len(result.attachments) == len(out["documents"])
    if status is Status.DONE:
        assert result.rfp_summary == out["rfp_summary"] and result.fitness == out["fitness"]
        assert result.questions == out["questions"]
        assert [q.question_id for q in result.questions] == [f"q{i}" for i in range(1, len(result.questions) + 1)]
        assert review.bid_result_queried and result.meta.bid_result_queried_at is not None
    else:
        reason = result.eligibility.early_exit_reason if status is Status.EARLY_EXIT else result.eligibility.waiting_reason
        assert result.reason_summary == reason
        assert not review.bid_result_queried


def test_retrieval_failure_remains_separate_from_agent_failure():
    request = load_request(DONE_FID, DONE_SCREEN)
    retrieval = RetrievalError("R2", "timeout", "검색 실패", cause=TimeoutError("network"))
    state = {"request": request, "documents": [], "eligibility": {"overall": "INELIGIBLE",
             "early_exit_reason": "자격 미충족"}, "stage": Stage.ELIGIBILITY, "status": "EARLY_EXIT",
             "retrieval_status": {"r2_candidates": {"outcome": "FAILED", "attempts": 2,
                 "error": retrieval.to_state(), "fallback": None}}}
    review = to_review_state(state)
    assert review.outcome is Status.EARLY_EXIT
    assert state["retrieval_status"]["r2_candidates"]["error"]["cause"] == "TimeoutError: network"
    assert "error" not in state


def test_failed_state_preserves_existing_agent_error_contract():
    error = AgentError(code=ErrorCode.INTERNAL_ERROR, message="실행 실패", stage=Stage.FITNESS)
    state = {"request": load_request(DONE_FID, DONE_SCREEN), "documents": [],
             "eligibility": {"overall": "ELIGIBLE"}, "stage": Stage.FITNESS,
             "status": "FAILED", "error": error}
    review = to_review_state(state)
    assert review.stage is Stage.FITNESS and review.outcome is Status.FAILED
    assert state["error"] is error
    agent = make_agent(fake_for(DONE_FID))
    result = agent._result(state["request"].request_id, review, datetime.now(timezone.utc), error)
    assert result.status is Status.FAILED and result.stage is Stage.FITNESS and result.error == error
    with pytest.raises(ValueError, match="AgentError"):
        to_review_state({**state, "error": None})


def test_zero_bid_rows_still_records_lookup(monkeypatch):
    monkeypatch.setattr("rag.workflow.graph.search_r1_qualification", lambda *_a, **_k: {})
    monkeypatch.setattr("rag.workflow.graph.search_r3", lambda *_a, **_k: {})
    monkeypatch.setattr("rag.workflow.graph.search_r1_rfp", lambda *_a, **_k: {})
    monkeypatch.setattr("rag.workflow.graph.search_r2_candidates", lambda *_a, **_k: {
        "r2_candidates": [], "retrieval_status": {"r2_candidates": {"outcome": "EMPTY"}}})
    agent = make_agent(fake_for(DONE_FID, no_bid_results=True))
    deps = FlowDeps(runner=agent.runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                    knowledge=agent.knowledge, progress=lambda *_: None)
    out = build_graph(deps, reference_path="unused-in-mock.json").invoke({
        "request": load_request(DONE_FID, DONE_SCREEN)})
    assert out["r2_matching"].results == []
    assert out["bid_result_queried"] is True
    assert to_review_state(out).bid_result_queried is True


def test_node_exception_carries_stage_even_without_state_update():
    def fail(_state):
        raise RuntimeError("agent failed")

    with pytest.raises(WorkflowNodeError) as caught:
        _at_stage(fail, Stage.FITNESS)({})
    assert caught.value.stage is Stage.FITNESS
    assert isinstance(caught.value.cause, RuntimeError)
    assert caught.value.__cause__ is caught.value.cause


def test_graph_invoke_failure_exposes_stage_to_caller(monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("검색 외 실행 실패")

    monkeypatch.setattr("rag.workflow.graph.search_r1_qualification", fail)
    agent = make_agent(fake_for(DONE_FID))
    deps = FlowDeps(runner=agent.runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                    knowledge=agent.knowledge, progress=lambda *_: None)
    with pytest.raises(WorkflowNodeError) as caught:
        build_graph(deps, reference_path="unused-in-mock.json").invoke({
            "request": load_request(DONE_FID, DONE_SCREEN)})
    assert caught.value.stage is Stage.ELIGIBILITY
    assert isinstance(caught.value.cause, RuntimeError)


def test_failure_before_documents_or_eligibility_keeps_partial_result_empty():
    request = load_request(DONE_FID, DONE_SCREEN)
    error = AgentError(code=ErrorCode.INTERNAL_ERROR, message="문서 확보 실패", stage=Stage.ELIGIBILITY)
    state = {"request": request, "status": "FAILED", "stage": Stage.ELIGIBILITY, "error": error}
    review = to_review_state(state)
    assert review.documents == [] and review.eligibility is None
    result = make_agent(fake_for(DONE_FID))._result(request.request_id, review, datetime.now(timezone.utc), error)
    assert result.status is Status.FAILED and result.attachments == [] and result.eligibility is None
