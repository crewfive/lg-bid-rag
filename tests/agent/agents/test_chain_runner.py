"""LLM을 부르지 않고 ChainAgentRunner의 도구 호출 루프·구조화 출력·재시도만 확인한다."""

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from agent.agents import chain_runner
from agent.agents.chain_runner import ChainAgentRunner
from agent.agents.eligibility.output import EligibilityDraft
from agent.agents.verifier.output import VerificationDraft, VerifyItem
from agent.knowledge.loader import get_knowledge
from agent.agents.runner import LLMOutputError
from tests.fixtures import FixtureDocumentSource, load_fixture_request


class FakeChat:
    """묶인 도구·출력 모델을 기록하고, 정해 둔 응답을 차례로 돌려준다(예외면 던진다)."""

    def __init__(self, replies):
        self.replies, self.seen, self.tools, self.response_format = list(replies), [], [], None

    def bind_tools(self, tools, tool_choice=None, strict=None):
        assert (tool_choice, strict) == ("auto", True)  # CrewAI와 같은 도구 정의
        self.tools = [t.name for t in tools]
        return self

    def bind(self, response_format=None):
        self.response_format = response_format
        return self

    def invoke(self, messages):
        self.seen.append(list(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def answer(draft):
    """도구 없는 Agent: response_format 구조화 출력."""
    return AIMessage(content=draft.model_dump_json(), additional_kwargs={"parsed": draft})


def text(draft):
    """도구 Agent: 최종 답을 JSON 텍스트로 낸다(CrewAI와 같은 방식)."""
    return AIMessage(content=draft.model_dump_json())


def search(query):
    return AIMessage(content="", tool_calls=[{"name": "document_search", "args": {"query": query, "file_kind": None},
                                              "id": "c0", "type": "tool_call"}])


def use(monkeypatch, *replies):
    fake = FakeChat(replies)
    monkeypatch.setattr(chain_runner, "build_chat", lambda role: fake)
    return fake


def validation_error():
    try:
        VerificationDraft.model_validate({"results": "not-a-list"})
    except ValidationError as exc:
        return exc


VERIFIED = VerificationDraft.model_validate({"results": [{"key": "k1", "result": "PASS"}]})


# CrewAI 1.15 generate_model_description으로 만든 문구의 해시(12-03, CrewAI 삭제 직전). 바뀌면 프롬프트가 바뀐 것
FORMAT_SHA = {
    "EligibilityDraft": "89c8025e2bae8594",
    "RequirementsDraft": "361619098c70ca26",
    "MatchDraft": "957974c203869ede",
    "FitnessDraft": "e5cc2a2e1bd26adb",  # 12-04 이슈 14: 유사 공고 why_similar·why_not_followed 설명 변경(적합도만, 자격 판정 불변)
    "VerificationDraft": "bd0ef1f33912b3d0",
    "RestrictionCheckDraft": "307a0936a0fb93a2",
}


def test_schema_text_is_unchanged_from_crewai():
    import hashlib

    from agent.agents import chain_runner as CR
    from agent.agents.fitness.output import FitnessDraft
    from agent.agents.matcher.output import MatchDraft
    from agent.agents.requirements.output import RequirementsDraft
    from agent.agents.verifier.output import RestrictionCheckDraft
    models = (EligibilityDraft, RequirementsDraft, MatchDraft, FitnessDraft, VerificationDraft, RestrictionCheckDraft)
    got = {m.__name__: hashlib.sha256(CR._format(m).encode()).hexdigest()[:16] for m in models}
    assert got == FORMAT_SHA


def test_verify_returns_structured_output(monkeypatch):
    fake = use(monkeypatch, answer(VERIFIED))
    item = VerifyItem(key="k1", claim="대기업 참여 가능", file_id="f1", page=2, quote="q", page_text="q")
    draft = ChainAgentRunner().verify(items=[item], context="eligibility")
    assert draft.results[0].result == "PASS"
    assert fake.response_format is VerificationDraft and fake.tools == []
    system, human = fake.seen[0]
    assert "독립 검증자" in system.content and "과업 설명 문장" in human.content
    assert human.content.startswith("\nCurrent Task: ") and human.content.endswith("Provide your complete response:")


def test_eligibility_runs_document_search_then_returns_draft(monkeypatch):
    req = load_fixture_request("fx_forecast_reissue")
    docs = [FixtureDocumentSource().fetch(a) for a in req.attachments]
    final = EligibilityDraft.model_validate({
        "conditions": [{"item": "LARGE_COMPANY", "verdict": "ELIGIBLE"}], "is_sw_project": True,
        "requirement_clause_fully_parsed": True, "rfp_checked": True})
    fake = use(monkeypatch, search("대기업"), text(final))
    draft = ChainAgentRunner().judge_eligibility(request=req, docs=docs, knowledge=get_knowledge(), cases=[],
                                                 feedback=[], human_notes=[])
    assert draft.conditions[0].verdict == "ELIGIBLE"
    assert fake.tools == ["document_search"] and fake.response_format is None  # 도구 루프는 response_format 없이
    tool_reply = fake.seen[1][-1]  # 두 번째 호출에는 검색 결과가 붙는다
    assert tool_reply.type == "tool" and "file_id" in tool_reply.content


def test_invalid_output_retries_once_then_raises(monkeypatch):
    use(monkeypatch, validation_error(), AIMessage(content="거절"))
    with pytest.raises(LLMOutputError):
        ChainAgentRunner().verify(items=[], context="eligibility")


def test_invalid_then_valid_output_recovers(monkeypatch):
    use(monkeypatch, validation_error(), answer(VERIFIED))
    assert ChainAgentRunner().verify(items=[], context="eligibility").results[0].key == "k1"


def test_tool_agent_converts_non_json_final_text(monkeypatch):
    """최종 텍스트가 JSON이 아니면 구조화 출력으로 한 번 변환한다(CrewAI converter와 같은 동작)."""
    req = load_fixture_request("fx_forecast_reissue")
    docs = [FixtureDocumentSource().fetch(a) for a in req.attachments]
    final = EligibilityDraft.model_validate({
        "conditions": [{"item": "LARGE_COMPANY", "verdict": "NEEDS_CHECK"}], "is_sw_project": None,
        "requirement_clause_fully_parsed": False, "rfp_checked": False})
    fake = use(monkeypatch, AIMessage(content="```json\n{...}\n```"), answer(final))
    draft = ChainAgentRunner().judge_eligibility(request=req, docs=docs, knowledge=get_knowledge(), cases=[],
                                                 feedback=[], human_notes=[])
    assert draft.conditions[0].verdict == "NEEDS_CHECK" and fake.response_format is EligibilityDraft
