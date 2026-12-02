"""R1 실패 처리(3-12)를 실제 R1 함수·실제 Agent 단계로 확인한다.

가짜는 임베딩, Agent runner, R3뿐이다(외부 호출 없음). Chroma는 tmp_path에 만든다.
R1 함수를 가짜로 바꾸면 '색인이 반쯤 된 채로 rfp_context를 부르는' 경우가 드러나지 않아서 따로 둔다.
"""

import logging
from types import SimpleNamespace

import pytest

from agent.agents.base import documents_text, pages_text
from agent.agents.eligibility import agent as eligibility_agent
from agent.agents.requirements import agent as requirements_agent
from agent.flow.flow import FlowDeps
from agent.sources.documents import Page
from agent.tools.document_search import find_qualification_pages
from contracts.schemas import AttachmentKind
from rag.r1 import index as r1_index
from rag.r1 import search as r1_search
from rag.r1.queries import RFP_CHAR_LIMIT, RFP_QUERIES
from rag.workflow import build_graph
from tests.fakes import fake_for
from tests.helpers import DONE_FID, DONE_SCREEN, load_request, make_agent

NOTICE_MARK, RFP_MARK = "공고서채움", "제안요청서채움"
WARNING = "R1 검색 실패, 기존 방식 사용"


class BadRequestError(Exception):
    status_code = 400


def embedding_client(fail_on=None):
    def create(model, input):
        if fail_on and any(fail_on in text for text in input):
            raise BadRequestError("embedding rejected")
        return SimpleNamespace(data=[SimpleNamespace(embedding=[float(len(t) % 7), 1.0, 0.5]) for t in input])
    return SimpleNamespace(embeddings=SimpleNamespace(create=create))


def rfp_first(docs):
    """원본 Requirements Agent의 순서: 제안요청서 먼저, 나머지 순서는 그대로."""
    return sorted(docs, key=lambda d: 0 if d.kind is AttachmentKind.RFP else 1)


def make_long(docs):
    """fixture 문서 뒤에 쪽을 붙여 40,000자를 넘긴다 (앞쪽은 그대로라 인용 검증은 그대로 통과)."""
    out = []
    for d in docs:
        mark = RFP_MARK if d.kind is AttachmentKind.RFP else NOTICE_MARK
        last = max(p.page for p in d.pages)
        extra = [Page(page=last + n, text=f"{n}. {mark} {n}\n" + f"{mark} 과업 인력 실적 평가 보안 내용을 적는다. " * 60)
                 for n in range(1, 31)]
        out.append(d.model_copy(update={"pages": [*d.pages, *extra]}))
    assert len(documents_text(out, limit=10 ** 9)) > RFP_CHAR_LIMIT
    return out


@pytest.fixture
def run(tmp_path, monkeypatch, caplog):
    def go(*, long=True, index_fail=None, search_fail=None):
        monkeypatch.setenv("RAG_CHROMA_PATH", str(tmp_path / "chroma"))
        monkeypatch.delenv("INCLUDE_RFP_INFO", raising=False)
        monkeypatch.setattr(r1_index, "make_embedding_client", lambda: embedding_client(index_fail))
        monkeypatch.setattr(r1_search, "make_embedding_client", lambda: embedding_client(search_fail))
        monkeypatch.setattr("rag.workflow.graph.search_r3", lambda *_args, **_kw: {})  # R3는 이 테스트의 대상이 아니다
        monkeypatch.setattr("rag.workflow.graph.search_r2_candidates", lambda state, **_kw: {
            "r2_candidates": [], "retrieval_status": {
                **state.get("retrieval_status", {}), "r2_candidates": {
                    "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}})
        request = load_request(DONE_FID, DONE_SCREEN)
        agent = make_agent(fake_for(DONE_FID))
        docs = [agent.doc_source.fetch(a) for a in request.attachments]
        # 공고서가 앞에 오게 해서, 노드가 정렬하지 않으면 원본과 달라지게 한다
        docs = sorted(docs, key=lambda d: 1 if d.kind is AttachmentKind.RFP else 0)
        assert [d.kind for d in docs][0] is AttachmentKind.NOTICE_DOC and docs[-1].kind is AttachmentKind.RFP
        docs = make_long(docs) if long else docs
        deps = FlowDeps(runner=agent.runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                        knowledge=agent.knowledge, progress=lambda *_: None)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="rag.workflow.r1_node"):
            out = build_graph(deps, reference_path="unused-in-mock.json").invoke(
                {"request": request, "documents": docs})
        assert out["workflow_step"] == "fitness"
        warnings = [r.getMessage() for r in caplog.records if WARNING in r.getMessage()]
        return SimpleNamespace(out=out, status=out["retrieval_status"], docs=docs, warnings=warnings,
                               judge=agent.runner.last_kwargs["judge_eligibility"],
                               analyze=agent.runner.last_kwargs["analyze_requirements"])
    return go


def assert_original_rfp_input(r):
    assert r.out["r1_rfp_text"] is None and "rfp_text" not in r.analyze
    assert documents_text(rfp_first(r.docs)) in requirements_agent.task_description(**r.analyze)


def test_long_documents_use_r1_for_both_files(run):
    r = run()
    assert [r.status[k]["outcome"] for k in ("r1_index", "r1_qualification", "r1_rfp")] == ["FOUND"] * 3
    assert all(r.status[k]["fallback"] is None for k in r.status)
    assert r.judge["qualification_pages"] == r.out["r1_qualification_pages"] != []
    text = r.analyze["rfp_text"]
    assert text == r.out["r1_rfp_text"] and 0 < len(text) <= RFP_CHAR_LIMIT
    assert NOTICE_MARK in text and RFP_MARK in text
    assert r.warnings == []


@pytest.mark.parametrize("fail_on", [NOTICE_MARK, RFP_MARK], ids=["first_file", "rfp_file"])
def test_index_failure_uses_original_input_for_both_agents(run, monkeypatch, fail_on):
    """색인이 비었거나 일부만 된 상태로 검색하면 rfp_context가 ""나 공고서만 담은 글을 정상 결과로 돌려준다."""
    for name in ("qualification_evidence", "rfp_context"):
        monkeypatch.setattr(f"rag.r1.{name}", lambda *_args, **_kw: pytest.fail("색인 실패 뒤에는 검색하지 않는다"))
    r = run(index_fail=fail_on)
    error = r.status["r1_index"]["error"]
    assert r.status["r1_index"]["outcome"] == "FAILED" and "embedding rejected" in error["message"]
    assert r.status["r1_qualification"] == {"outcome": "FALLBACK", "attempts": 0, "error": error,
                                            "fallback": "original_qualification_pages_selected"}
    assert r.status["r1_rfp"] == {"outcome": "FALLBACK", "attempts": 0, "error": error,
                                  "fallback": "original_documents_text_selected"}
    assert r.out["r1_qualification_pages"] is None and "qualification_pages" not in r.judge
    assert pages_text(find_qualification_pages(r.docs)) in eligibility_agent.task_description(**r.judge)
    assert_original_rfp_input(r)
    assert len(r.warnings) == 2 and all("색인 실패" in w and "embedding rejected" in w for w in r.warnings)


def test_rfp_query_embedding_failure_uses_original_input(run):
    r = run(search_fail=RFP_QUERIES[2]["text"])
    assert r.status["r1_index"]["outcome"] == r.status["r1_qualification"]["outcome"] == "FOUND"
    assert r.judge["qualification_pages"] == r.out["r1_qualification_pages"] != []
    status = r.status["r1_rfp"]
    assert (status["outcome"], status["attempts"], status["fallback"]) == (
        "FALLBACK", 1, "original_documents_text_selected")
    assert "embedding rejected" in status["error"]["message"]
    assert_original_rfp_input(r)
    assert len(r.warnings) == 1 and "embedding rejected" in r.warnings[0] and "색인 실패" not in r.warnings[0]


def test_short_documents_are_passed_in_the_original_order(run):
    r = run(long=False)
    assert r.status["r1_rfp"]["outcome"] == "FOUND"
    assert r.analyze["rfp_text"] == documents_text(rfp_first(r.docs)) != documents_text(r.docs)
    assert r.out["documents"] == r.docs  # State의 문서 순서는 바꾸지 않는다
