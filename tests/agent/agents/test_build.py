"""LLM을 부르지 않고 Agent·Task 생성과 프롬프트 내용만 확인한다."""

import pytest

from agent.agents.eligibility import agent as eligibility
from agent.agents.fitness import agent as fitness
from agent.agents.matcher import agent as matcher
from agent.agents.requirements import agent as requirements
from agent.agents.verifier import agent as verifier
from agent.agents.verifier.output import VerifyItem
from agent.knowledge.leakage import case_post_dates, filter_eligibility_cases, filter_project_cases
from agent.knowledge.loader import get_knowledge
from contracts.schemas import Competition, History, Mode
from agent.sources.bid_results import FixtureBidResultSource
from tests.fixtures import FixtureDocumentSource
from tests.fixtures import load_fixture_request
from tests.helpers import run_done


@pytest.fixture(autouse=True)
def fake_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")


def ctx(fid, mode=Mode.OPERATION):
    req = load_fixture_request(fid).model_copy(update={"mode": mode})
    return req, [FixtureDocumentSource().fetch(a) for a in req.attachments]


def test_eligibility_prompt_contains_rules_and_no_leak():
    req, docs = ctx("fx_forecast_reissue", Mode.EVALUATION)
    k = get_knowledge()
    cases = filter_eligibility_cases(k.eligibility_cases, mode=req.mode, bid_no=req.notice.bid_no,
                                     posted_at=req.notice.posted_at, case_dates=case_post_dates(k), project_cases=k.project_cases)
    crew = eligibility.build_crew(request=req, docs=docs, knowledge=k, cases=cases, feedback=[], human_notes=[])
    text = crew.tasks[0].description
    assert "가능-3" in text and "제48조 제3항에 따라 대기업" in text  # 규칙 + 공고서 자격 쪽
    assert "R26BK01284664" not in text and "R26BK01404313" not in text  # 같은 사업 사례·이전 공고 누출 없음
    assert crew.agents[0].tools and crew.agents[0].allow_delegation is False


def test_requirements_and_verifier_prompts():
    req, docs = ctx("fx_kosaf_ismp")
    text = requirements.build_crew(request=req, docs=docs, feedback=[], human_notes=["재분석 사유: x"]).tasks[0].description
    assert "Ⅴ. 입찰참가자격" in text and "재분석 사유: x" in text
    item = VerifyItem(key="LARGE_COMPANY:", claim="가능", file_id="f2", page=3, quote="대기업 참여 제한 예외 지원", page_text="...")
    assert "과업 설명 문장" in verifier.build_crew(items=[item], context="eligibility").tasks[0].description


async def test_matcher_and_fitness_prompts():
    res, _, _ = await run_done()
    req, _ = ctx("fx_forecast_reissue")
    k = get_knowledge()
    rows = FixtureBidResultSource().search(before=req.notice.posted_at.date())
    m = matcher.build_crew(request=req, requirements=res.rfp_summary, candidates=rows[:3], bid_source=FixtureBidResultSource())
    assert rows[0].bid_no in m.tasks[0].description
    cases = filter_project_cases(k.project_cases, mode=req.mode, bid_no=req.notice.bid_no, posted_at=req.notice.posted_at)
    f = fitness.build_crew(request=req, requirements=res.rfp_summary, eligibility=res.eligibility, knowledge=k,
                           cases=cases, history=History(), competition=Competition(), human_notes=[])
    text = f.tasks[0].description
    assert "공고를 거르지 않고" in text and "표본 0건" in text and "C5" in text
