"""R2·R3 결과를 받는 단계 함수 인자 (가짜 runner, LLM 호출 없음).
- 인자가 None이면 기존 흐름과 같다(기존 테스트가 그대로 통과하는 것으로 확인)
- R3: case_ready인 선례만 사례로 넘기고 나머지는 뺀다. []이면 선례 없음
"""

import pytest

from agent.flow import flow as FL
from agent.flow.rag_inputs import precedent_cases
from agent.knowledge.models import EligibilityCase
from tests.fakes import fake_for
from tests.helpers import DONE_FID, DONE_SCREEN, load_request, make_agent

CASE = dict(biz_seq=901, name="과거 SW 유지관리", bid_no="R25BK09990001", is_reissue=False, org="과거기관",
            amount_eok=12.0, info_project="예", sme_product="아니오", screen_large_company="아니오", verdict="불가",
            signal_codes=["불가-1"], evidence_location="000/공고서.hwp / 2. 참가자격", evidence_text="대기업은 참여할 수 없습니다")


def r3_hit(id_, ready=True):
    meta = {**CASE, "case_ready": ready, "reference_status": "ready" if ready else "unreviewed",
            "case_missing_fields": [] if ready else ["verdict", "signal_codes", "evidence_text"]}
    return {"id": id_, "text": "선례 본문", "score": 0.1, "metadata": meta}


@pytest.fixture
def ctx():
    req = load_request(DONE_FID, DONE_SCREEN)
    agent = make_agent(fake_for(DONE_FID))
    deps = FL.FlowDeps(runner=agent.runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                       knowledge=agent.knowledge, progress=lambda *_: None)
    docs = [deps.doc_source.fetch(a) for a in req.attachments]
    return deps, req, docs


def test_r3_contract_fields_match_case_model():
    from rag.r3 import ELIGIBILITY_CASE_FIELDS
    assert set(ELIGIBILITY_CASE_FIELDS) == set(EligibilityCase.model_fields)


def test_precedent_cases_keeps_only_ready():
    cases, skipped = precedent_cases([r3_hit("R3:a"), r3_hit("R3:b", ready=False)])
    assert cases == [EligibilityCase(**CASE)]
    assert skipped == [{"id": "R3:b", "reference_status": "unreviewed",
                        "case_missing_fields": ["verdict", "signal_codes", "evidence_text"]}]


@pytest.mark.parametrize(("hits", "expected"), [([r3_hit("R3:a"), r3_hit("R3:b", ready=False)], [EligibilityCase(**CASE)]),
                                                ([], [])])
def test_judge_eligibility_uses_precedents(ctx, hits, expected):
    deps, req, docs = ctx
    FL.judge_eligibility(deps, req, docs, [], precedents=hits)
    assert deps.runner.last_kwargs["judge_eligibility"]["cases"] == expected


def test_judge_eligibility_without_precedents_uses_knowledge(ctx):
    deps, req, docs = ctx
    FL.judge_eligibility(deps, req, docs, [])
    assert deps.runner.last_kwargs["judge_eligibility"]["cases"]  # 기존 사례 선택 (누출 방지 후 knowledge)
