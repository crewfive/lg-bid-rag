"""R1 결과를 받는 선택 인자 (5단계, 지시문 (a) 방식). LLM·OpenAI 호출 없음.
- 인자가 없으면 두 runner의 프롬프트가 원본과 글자까지 같다
- qualification_pages / rfp_text를 주면 그 글이 프롬프트에 들어간다
- 문서 검색 도구: r1_scope 있음 → R1 결과, R1 실패 → 원본 대체 + WARNING, 설정 꺼짐 → 원본
"""

import json
import logging
from types import SimpleNamespace

import pytest

from agent.agents import chain_runner as CR
from agent.agents import runner as RR
from agent.agents.base import documents_text, pages_text
from agent.agents.eligibility import agent as EA
from agent.agents.requirements import agent as RA
from agent.flow import flow as FL
from agent.knowledge.loader import get_knowledge
from agent.tools import search_tool
from agent.tools.crew_tools import DocumentSearchTool
from agent.tools.document_search import find_qualification_pages, search_documents
from contracts.schemas import AttachmentKind
from rag.common.errors import RetrievalError
from tests.fixtures import FixtureDocumentSource, load_fixture_request

R1_PAGES = [{"file_id": "f9", "file_name": "R1근거.hwp", "kind": "NOTICE_DOC", "page": 7, "text": "R1이 찾은 참가자격 조항 문장",
             "section_path": "3. 참가자격", "query_ids": ["Q1"]}]
R1_RFP = "### R1입력.hwp (file_id=f9, RFP) 구간 3\nR1이 채운 제안요청서 입력"


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.delenv("R1_TOOL_SEARCH", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")  # build_llm이 키를 찾음. 호출은 하지 않는다
    req = load_fixture_request("fx_kosaf_ismp")
    src = FixtureDocumentSource()
    docs = [src.fetch(a) for a in req.attachments]
    k = get_knowledge()
    elig = dict(request=req, docs=docs, knowledge=k, cases=k.eligibility_cases[:3], human_notes=["메모"], feedback=[])
    rfp = dict(request=req, docs=docs, knowledge=k, human_notes=["메모"], feedback=[])
    return SimpleNamespace(req=req, docs=docs, k=k, elig=elig, rfp=rfp)


def chain_prompt(monkeypatch, method, kw):
    seen = {}

    def fake_invoke(agent, role, output, task, tools=(), max_iter=1, retries=1):
        seen.update(task=task, tools=list(tools))
        raise StopIteration
    monkeypatch.setattr(CR, "_invoke", fake_invoke)
    with pytest.raises(StopIteration):
        getattr(CR.ChainAgentRunner(), method)(**kw)
    return seen


def crew_prompt(monkeypatch, method, kw):
    seen = {}

    def fake_kickoff(build, output, retries=1):
        crew = build()
        seen.update(task=crew.tasks[0].description, tools=list(crew.agents[0].tools))
        raise StopIteration
    monkeypatch.setattr(RR, "_kickoff", fake_kickoff)
    with pytest.raises(StopIteration):
        getattr(RR.CrewAgentRunner(), method)(**kw)
    return seen


# ---------------------------------------------------------------- 인자 없음 = 원본

def test_eligibility_prompt_without_arg_is_original(ctx, monkeypatch):
    original = EA.task_description(**ctx.elig, qualification_pages=find_qualification_pages(ctx.docs))
    assert EA.task_description(**ctx.elig) == original
    assert chain_prompt(monkeypatch, "judge_eligibility", ctx.elig)["task"] == original
    assert crew_prompt(monkeypatch, "judge_eligibility", ctx.elig)["task"] == original


def test_empty_pages_and_fallback_use_distinct_evidence(ctx, monkeypatch):
    calls = []
    original_pages = [{"file_id": "f1", "file_name": "notice.hwp", "kind": "NOTICE_DOC",
                       "page": 1, "text": "기존 검색 근거"}]
    monkeypatch.setattr(EA, "find_qualification_pages", lambda docs: calls.append(docs) or original_pages)
    empty_prompt = EA.task_description(**ctx.elig, qualification_pages=[])
    fallback_prompt = EA.task_description(**ctx.elig, qualification_pages=None)
    assert calls == [ctx.docs]
    assert pages_text(original_pages) not in empty_prompt
    assert pages_text(original_pages) in fallback_prompt


def test_rfp_prompt_without_arg_is_original(ctx, monkeypatch):
    ordered = sorted(ctx.docs, key=lambda d: 0 if d.kind is AttachmentKind.RFP else 1)
    original = RA.task_description(**ctx.rfp, rfp_text=documents_text(ordered))
    assert RA.task_description(**ctx.rfp) == original
    assert chain_prompt(monkeypatch, "analyze_requirements", ctx.rfp)["task"] == original
    assert crew_prompt(monkeypatch, "analyze_requirements", ctx.rfp)["task"] == original


def test_flow_passes_args_only_when_given(ctx):
    calls = []

    class Stop(Exception):
        pass

    class Runner:
        def judge_eligibility(self, **kw):
            calls.append(kw)
            raise Stop

        def analyze_requirements(self, **kw):
            calls.append(kw)
            raise Stop
    deps = SimpleNamespace(runner=Runner(), knowledge=ctx.k)
    for call in (lambda: FL.judge_eligibility(deps, ctx.req, ctx.docs, []),
                 lambda: FL.analyze_requirements(deps, ctx.req, ctx.docs, [], None, "")):
        with pytest.raises(Stop):
            call()
    assert "qualification_pages" not in calls[0] and "rfp_text" not in calls[1]  # 원본과 같은 인자
    calls.clear()
    with pytest.raises(Stop):
        FL.judge_eligibility(deps, ctx.req, ctx.docs, [], qualification_pages=R1_PAGES)
    with pytest.raises(Stop):
        FL.analyze_requirements(deps, ctx.req, ctx.docs, [], None, "", rfp_text=R1_RFP)
    assert calls[0]["qualification_pages"] == R1_PAGES and calls[1]["rfp_text"] == R1_RFP


# ---------------------------------------------------------------- 인자를 주면 그 글을 쓴다

def test_qualification_pages_go_into_both_runner_prompts(ctx, monkeypatch):
    kw = {**ctx.elig, "qualification_pages": R1_PAGES}
    for prompt in (chain_prompt(monkeypatch, "judge_eligibility", kw), crew_prompt(monkeypatch, "judge_eligibility", kw)):
        assert pages_text(R1_PAGES) in prompt["task"]
        assert pages_text(find_qualification_pages(ctx.docs)) not in prompt["task"]


def test_rfp_text_goes_into_both_runner_prompts(ctx, monkeypatch):
    kw = {**ctx.rfp, "rfp_text": R1_RFP}
    for prompt in (chain_prompt(monkeypatch, "analyze_requirements", kw), crew_prompt(monkeypatch, "analyze_requirements", kw)):
        assert R1_RFP in prompt["task"] and documents_text(ctx.docs) not in prompt["task"]


# ---------------------------------------------------------------- 문서 검색 도구

R1_HITS = [{"file_id": "f1", "file_name": "R1.hwp", "kind": "RFP", "page": 3, "text": "R1 하이브리드 결과"}]


def test_r1_scope_from_request(ctx, monkeypatch):
    assert search_tool.r1_scope_for(ctx.req) is None  # 설정 기본 꺼짐
    monkeypatch.setenv("R1_TOOL_SEARCH", "1")
    scope = search_tool.r1_scope_for(ctx.req)
    n = ctx.req.notice
    assert (scope.bid_no, scope.bid_ord) == (n.bid_no, n.bid_ord)
    assert scope.filters == {"mode": ctx.req.mode.value, "target_posted_at": int(n.posted_at.strftime("%Y%m%d"))}


def test_tool_uses_r1_when_scope_is_given(ctx, monkeypatch):
    seen, ids = {}, []

    def r1(query, bid_no, bid_ord, filters, top_k=3, *, kind=None, file_ids=None, embed_client=None):
        ids.append(file_ids)
        seen.update(query=query, bid=(bid_no, bid_ord), filters=filters, top_k=top_k, kind=kind)
        return R1_HITS
    monkeypatch.setattr("rag.r1.search_documents", r1)
    scope = search_tool.R1Scope("B1", "000", {"mode": "OPERATION", "target_posted_at": 20261101})
    assert json.loads(search_tool.run_search(ctx.docs, "입찰참가자격", "RFP", scope)) == R1_HITS
    assert seen == {"query": "입찰참가자격", "bid": ("B1", "000"), "filters": scope.filters, "top_k": 3, "kind": "RFP"}
    assert json.loads(DocumentSearchTool(ctx.docs, r1_scope=scope)._run("입찰참가자격")) == R1_HITS  # Crew 도구도 같음
    assert ids == [[d.file_id for d in ctx.docs if d.ok]] * 2  # 범위는 도구가 받은 docs


def test_tool_falls_back_to_original_on_r1_failure(ctx, monkeypatch, caplog):
    def r1(*a, **k):
        raise RetrievalError(source="R1", reason="server_error", message="chroma down")
    monkeypatch.setattr("rag.r1.search_documents", r1)
    scope = search_tool.R1Scope("B1", "000", {"mode": "OPERATION", "target_posted_at": 20261101})
    with caplog.at_level(logging.WARNING, logger="agent.tools.search_tool"):
        out = search_tool.run_search(ctx.docs, "입찰참가자격 대기업", None, scope)
    assert out == search_tool.run_search(ctx.docs, "입찰참가자격 대기업")  # 재시도 없이 바로 원본 결과
    assert "R1 검색 실패, 기존 방식 사용" in caplog.text and "server_error" in caplog.text


def test_tool_falls_back_to_original_when_r1_returns_nothing(ctx, monkeypatch, caplog):
    # 공고가 색인되지 않았으면 R1은 오류 대신 0건을 준다 → 원본 검색으로 대체
    monkeypatch.setattr("rag.r1.search_documents", lambda *a, **k: [])
    scope = search_tool.R1Scope("B1", "000", {"mode": "OPERATION", "target_posted_at": 20261101})
    with caplog.at_level(logging.WARNING, logger="agent.tools.search_tool"):
        out = search_tool.run_search(ctx.docs, "입찰참가자격 대기업", None, scope)
    assert out == search_tool.run_search(ctx.docs, "입찰참가자격 대기업") and out != "검색 결과 없음"
    assert "R1 검색 실패, 기존 방식 사용" in caplog.text and "R1 0건" in caplog.text


def test_tool_without_scope_or_with_setting_off_is_original(ctx, monkeypatch):
    def r1(*a, **k):
        raise AssertionError("R1을 부르면 안 됨")
    monkeypatch.setattr("rag.r1.search_documents", r1)
    expected = search_documents(ctx.docs, "입찰참가자격", top_k=3)
    assert json.loads(search_tool.run_search(ctx.docs, "입찰참가자격")) == expected
    prompt = chain_prompt(monkeypatch, "judge_eligibility", ctx.elig)  # 설정 꺼짐 → runner가 scope를 만들지 않음
    assert json.loads(prompt["tools"][0].invoke({"query": "입찰참가자격", "file_kind": None})) == expected


def test_runners_pass_scope_to_tools_when_setting_is_on(ctx, monkeypatch):
    monkeypatch.setenv("R1_TOOL_SEARCH", "1")
    monkeypatch.setattr("rag.r1.search_documents", lambda *a, **k: R1_HITS)
    chain_tool = chain_prompt(monkeypatch, "analyze_requirements", ctx.rfp)["tools"][0]
    assert json.loads(chain_tool.invoke({"query": "과업", "file_kind": None})) == R1_HITS
    crew_tool = crew_prompt(monkeypatch, "judge_eligibility", ctx.elig)["tools"][0]
    assert json.loads(crew_tool._run("과업")) == R1_HITS


# ---------------------------------------------------------------- R1 filters 예외

def test_r1_does_not_require_business_group_id_in_evaluation_mode():
    from rag.r1.search import _validate_filters

    _validate_filters({"mode": "EVALUATION", "target_posted_at": 20261101})  # 사업 그룹 없이도 통과
    with pytest.raises(RetrievalError) as ei:
        _validate_filters({"mode": "EVALUATION", "target_posted_at": "2026-11-01"})
    assert ei.value.reason == "invalid_filter"
    with pytest.raises(RetrievalError):
        _validate_filters({"mode": "EVALUATION", "target_posted_at": 20261101, "target_business_group_id": 3})
