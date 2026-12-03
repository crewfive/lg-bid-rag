"""runner를 연결한 그래프가 단계 함수를 직접 부른 것과 같은 자격 확인·제안요청서 분석 결과를 내는지 (가짜 runner, LLM 호출 없음).

기존 Flow와의 비교였으나 서버가 그래프로 바뀌어(12-03) 직접 호출과 비교한다."""

import pytest

from agent.flow.flow import FlowDeps, analyze_requirements, judge_eligibility
from contracts.schemas import Eligibility, Overall
from rag.workflow import build_graph
from tests.fakes import fake_for
from tests.helpers import DONE_FID, DONE_SCREEN, load_request, make_agent

CASES = [
    (DONE_FID, DONE_SCREEN, "fitness"),
    ("fx_patent_research", None, "fitness"),
    ("fx_edufine_pmo", None, "early_exit"),
    ("fx_kimst_maint", None, "waiting_human"),
]


@pytest.mark.parametrize(("fid", "screen", "step"), CASES)
async def test_graph_matches_flow(fid, screen, step, monkeypatch):
    # 기존 Agent 비교 테스트에서는 검색을 격리한다. 검색 연결 계약은 별도 테스트가 검증한다.
    monkeypatch.setattr("rag.workflow.graph.search_r1_qualification", lambda *_args, **_kw: {})
    monkeypatch.setattr("rag.workflow.graph.search_r3", lambda *_args, **_kw: {})
    monkeypatch.setattr("rag.workflow.graph.search_r1_rfp", lambda *_args, **_kw: {})
    monkeypatch.setattr("rag.workflow.graph.search_r2_candidates", lambda *_args, **_kw: {
        "r2_candidates": [], "retrieval_status": {"r2_candidates": {"outcome": "EMPTY"}}})
    req = load_request(fid, screen)

    def deps():
        agent = make_agent(fake_for(fid))  # 같은 문서·개찰결과·지식 소스를 양쪽에 쓴다
        return FlowDeps(runner=agent.runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                        knowledge=agent.knowledge, progress=lambda *_: None)
    direct = deps()
    docs = [direct.doc_source.fetch(a) for a in req.attachments]
    eligibility, is_sw, sw_basis = judge_eligibility(direct, req, docs, [])  # 검색 없음 = 원본 입력
    summary = (analyze_requirements(direct, req, docs, [], is_sw, sw_basis)[0]
               if eligibility.overall is Overall.ELIGIBLE else None)

    out = build_graph(deps(), reference_path="unused-in-mock.json").invoke({"request": req})

    assert out["workflow_step"] == step
    # 상태는 dict라 응답 제외 필드(screen_value·signal_code)가 빠진다. 응답 계약과 같은 덤프로 비교
    assert Eligibility.model_validate(out["eligibility"]).model_dump() == eligibility.model_dump()
    if step == "fitness":
        assert out["rfp_summary"] == summary
