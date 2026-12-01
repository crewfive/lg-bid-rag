"""R2·R3 결과를 받는 단계 함수 인자 (가짜 runner, LLM 호출 없음).
- 인자가 None이면 기존 흐름과 같다(기존 테스트가 그대로 통과하는 것으로 확인)
- R3: case_ready인 선례만 사례로 넘기고 나머지는 뺀다. []이면 선례 없음
- R2: 개찰결과가 없는 후보도 버리지 않고, 과업 요약·검수된 분야 참고가 프롬프트에 들어간다
"""

import pytest

from agent.agents.fitness import agent as FA
from agent.agents.matcher import agent as MA
from agent.flow import flow as FL
from agent.flow.rag_inputs import candidate_rows, precedent_cases, reference_notes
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


def r2_candidate(bid_no, text="과업 요약 글"):
    return {"id": f"R2:{bid_no}:000:task_summary", "text": text, "score": -0.2,
            "metadata": {"bid_no": bid_no, "bid_ord": "000", "title": "R2 유사 사업", "agency": "R2기관",
                         "posted_at": 20250101}}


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
    assert set(ELIGIBILITY_CASE_FIELDS) <= set(EligibilityCase.model_fields)
    assert {"summary", "scope_limitations", "evidence_verified"} <= set(EligibilityCase.model_fields)


def test_precedent_cases_keeps_only_ready():
    cases, skipped = precedent_cases([r3_hit("R3:a"), r3_hit("R3:b", ready=False)])
    assert cases == [EligibilityCase(**CASE, case_id="R3:a")]
    assert skipped == [{"id": "R3:b", "reference_status": "unreviewed",
                        "case_missing_fields": ["verdict", "signal_codes", "evidence_text"]}]


def test_partial_reference_without_screen_fields_is_used():
    # R3 새 후보 선례: 검수 통과(partial)인데 화면·사업 정보 6칸이 없어 case_ready=False
    blank = dict.fromkeys(["biz_seq", "is_reissue", "amount_eok", "info_project", "sme_product", "screen_large_company"])
    hit = r3_hit("R3:new")
    hit["metadata"].update(blank, case_ready=False, reference_status="partial", case_missing_fields=list(blank))
    cases, skipped = precedent_cases([hit])
    assert skipped == [] and cases[0].verdict == "불가" and cases[0].is_reissue is None
    from agent.agents.eligibility.agent import _cases
    assert "재공고 여부 미기재, 화면 대기업 표시=미기재" in _cases(cases)


def test_r3_case_prompt_shows_summary_scope_and_unverified_evidence():
    from agent.agents.eligibility.agent import _cases
    hit = r3_hit("R3:s")
    hit["metadata"].update(summary="공고명: 과거 사업\n[조건] 정보화사업: 예", scope_limitations=None, evidence_verified=False)
    line = _cases(precedent_cases([hit])[0])
    assert "근거 문장(원문 대조 전): 대기업은 참여할 수 없습니다" in line
    assert "/ 요약: 공고명: 과거 사업 / [조건] 정보화사업: 예 / 적용 범위 제한: 미확인" in line
    assert line.endswith("이 공고 문서에 근거 문장이 있을 때만 그 문장으로 판정합니다.")  # R3 선례 사용 범위
    knowledge_line = _cases([EligibilityCase(**CASE)])  # 자격확인 시트 사례는 원본 모양 그대로(사용 범위 문구 없음)
    assert knowledge_line.endswith("근거 문장: 대기업은 참여할 수 없습니다")


@pytest.mark.parametrize(("hits", "expected"), [([r3_hit("R3:a"), r3_hit("R3:b", ready=False)], [EligibilityCase(**CASE, case_id="R3:a")]),
                                                ([], [])])
def test_judge_eligibility_uses_precedents(ctx, hits, expected):
    deps, req, docs = ctx
    FL.judge_eligibility(deps, req, docs, [], precedents=hits)
    assert deps.runner.last_kwargs["judge_eligibility"]["cases"] == expected


def test_judge_eligibility_without_precedents_uses_knowledge(ctx):
    deps, req, docs = ctx
    FL.judge_eligibility(deps, req, docs, [])
    assert deps.runner.last_kwargs["judge_eligibility"]["cases"]  # 기존 사례 선택 (누출 방지 후 knowledge)


def test_candidate_rows_dedup_and_unknown_result():
    rows, summaries, ids = candidate_rows([r2_candidate("R99X1"), r2_candidate("R99X1", "중복"),
                                           {"id": "R2:nodate", "text": "", "metadata": {"bid_no": "R99X2"}}], [])
    assert [(r.bid_no, r.outcome, r.org) for r in rows] == [("R99X1", "미확인", "R2기관")]
    assert summaries == {"R99X1": "과업 요약 글"} and ids == {"R99X1": "R2:R99X1:000:task_summary"}


def test_reference_notes_skips_unreviewed():
    refs = [{"bid_no": "A", "fields": [{"name": "분야: 공공행정", "value": "Y", "reason": "과업 근거"}]},
            {"bid_no": "B", "fields": [], "reference_status": "unreviewed"}]
    assert reference_notes(refs) == {"A": "분야: 공공행정=Y(과업 근거)"}


def test_match_without_candidates_calls_runner_like_before(ctx):
    deps, req, docs = ctx
    summary, _ = FL.analyze_requirements(deps, req, docs, [], True, "")
    m = FL.match_candidates(deps, req, summary)
    assert "summaries" not in deps.runner.last_kwargs["match_similar"]
    assert m.r2_ids == {} and m.selected_ids == []


def test_r2_candidates_through_matching_and_fitness(ctx):
    deps, req, docs = ctx
    e, sw, basis = FL.judge_eligibility(deps, req, docs, [])
    summary, _ = FL.analyze_requirements(deps, req, docs, [], sw, basis)

    m = FL.match_candidates(deps, req, summary, candidates=[r2_candidate("R99X1")])
    kw = deps.runner.last_kwargs["match_similar"]
    assert [c.bid_no for c in kw["candidates"]] == ["R99X1"]
    assert "과업 요약: 과업 요약 글" in MA.task_description(**kw)
    assert m.selected_ids == ["R2:R99X1:000:task_summary"] and m.candidate_ids == m.selected_ids

    refs = [{"bid_no": "R99X1", "fields": [{"name": "분야: 공공행정", "value": "Y", "reason": None}]}]
    fitness, _ = FL.review_fitness(deps, req, docs, e, summary, sw, basis, [], m, suitability_refs=refs)
    kw = deps.runner.last_kwargs["review_fitness"]
    assert [r.bid_no for r, _ in kw["similar"]] == ["R99X1"]  # 개찰결과가 없어도 남는다
    assert "과거 분야 분류(참고값, 현재 공고 판단 아님): 분야: 공공행정=Y" in FA.task_description(**kw)
    assert fitness.opinion is not None


def test_r2_empty_candidates_skips_matching(ctx):
    deps, req, docs = ctx
    summary, _ = FL.analyze_requirements(deps, req, docs, [], True, "")
    m = FL.match_candidates(deps, req, summary, candidates=[])
    assert "match_similar" not in deps.runner.calls and m.draft.similar == []
