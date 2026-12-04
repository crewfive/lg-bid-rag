"""서비스(GraphBidReviewAgent)가 LangGraph로 돌 때 실제 R1·R2·R3 검색(Chroma·OpenAI)을 부르지 않게 한다.

검색 결과가 없으면 단계 함수는 원본 방식(R1 없음, 자격확인 시트 사례)으로 돈다. 매칭은 R2 대신 기존 후보 방식
(candidates=None: 테스트의 개찰결과로 후보를 고름)으로 돌려, Agent 로직 테스트가 R2 없이도 매칭·과거 이력까지 지나가게 한다.
검색 노드 연결은 tests/rag/·tests/workflow/가 따로 검사하므로 거기는 막지 않는다.
"""

import pytest

EMPTY_R2 = {"r2_candidates": [], "retrieval_status": {"r2_candidates": {"outcome": "EMPTY"}}}


@pytest.fixture(autouse=True)
def isolate_graph_retrieval(request, monkeypatch):
    monkeypatch.setenv("R3_REFERENCE_PATH", "unused-in-tests.json")
    if request.node.nodeid.startswith(("tests/rag/", "tests/workflow/")):
        return
    for name in ("search_r1_qualification", "search_r3", "prepare_r1_rfp_index", "search_r1_rfp"):
        monkeypatch.setattr(f"workflow.graph.{name}", lambda *_a, **_k: {})
    monkeypatch.setattr("workflow.graph.search_r2_candidates", lambda *_a, **_k: EMPTY_R2)
    from agent.flow.flow import match_candidates
    monkeypatch.setattr("workflow.graph.match_candidates",
                        lambda deps, request, summary, candidates=None: match_candidates(deps, request, summary))
