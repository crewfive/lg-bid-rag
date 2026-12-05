import pytest

from contracts.schemas import (
    AiOpinion,
    ErrorCode,
    HumanVerdict,
    Overall,
    ReanalyzeRequest,
    ResumeRequest,
    Stage,
    Status,
    Verdict,
)
from tests.fixtures import load_fixture_request
from tests.fakes import fake_for
from tests.helpers import DONE_FID, DONE_SCREEN, load_request, make_agent, review, run, run_done


@pytest.mark.parametrize("fid,status,opinion", [
    # 화면 대기업 '아니오' + 공고서 재발주 예외(가능) → 공고서 우선으로 끝까지 진행 (2026-10-17, 사람 확인 규칙 삭제)
    ("fx_forecast_reissue", Status.DONE, AiOpinion.RECOMMEND_REVIEW),
    ("fx_edufine_pmo", Status.EARLY_EXIT, AiOpinion.RECOMMEND_EXCLUDE),
    # 33.1억(코드) + ISMP 10억 이상(코드) + SW 아닌 용역(가짜 LLM), 과거 데이터 없음 → 60 / 80 = 75점 높음
    ("fx_kosaf_ismp", Status.DONE, AiOpinion.RECOMMEND_REVIEW),
    ("fx_kimst_maint", Status.WAITING_HUMAN, AiOpinion.HOLD),
    # 9.9억 + 연구용역: C3는 적합도 LLM이 아니라 자격 확인 Agent의 'SW 사업 아님'을 따라 충족 → 보통 → 정밀 검토 권장
    # (전에는 가짜 적합도 LLM이 자격 확인과 반대로 C3 미충족을 내 제외 권장이었음)
    ("fx_patent_research", Status.DONE, AiOpinion.RECOMMEND_REVIEW),
])
async def test_fixture_paths(fid, status, opinion):
    res, _, _ = await run(fid)
    assert res.error is None, res.error
    assert res.status is status and res.ai_opinion is opinion
    assert res.reason_summary


async def test_section_nulls_follow_status_table():
    res, runner, _ = await run("fx_edufine_pmo")
    assert res.eligibility and res.rfp_summary is None and res.fitness is None and res.questions is None
    assert res.fit_summary is None
    assert "analyze_requirements" not in runner.calls
    res, _, _ = await run("fx_kimst_maint")
    assert res.stage is Stage.ELIGIBILITY and res.eligibility.waiting_reason
    assert len(res.attachments) == 3 and res.attachments[2].parse_status == "FAILED"


async def test_done_result_has_all_sections():
    res, _, _ = await run_done()
    assert res.rfp_summary.scope.evidence.verified
    assert res.fitness.history.sample_size > 0 and res.questions[0].question_id == "q1"
    assert res.meta.bid_result_queried_at is not None
    fs = res.fit_summary
    assert [c.key for c in fs.criteria] == ["C1", "C2", "C3", "C4", "C5"]
    assert all(c.reference.startswith("기준표_2026:") for c in fs.criteria)
    assert {h.key for h in fs.history} == {"same_org", "similar_projects"} and fs.limits
    # 응답에는 최종 점수만. A/B/C 집계 내역은 로그로만 (2026-10-11 회의 결정)
    assert set(fs.model_dump()) == {"criteria", "history", "competition", "limits", "score", "score_provisional"}
    assert 0 <= fs.score <= 100 and fs.score_provisional is False


async def test_scores_are_logged_not_returned(caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="workflow.service"):
        res, _, _ = await run_done()
    logged = "\n".join(r.getMessage() for r in caplog.records if "[score]" in r.getMessage())
    assert f"notice_id={res.notice_id}" in logged
    assert f"종합 {res.fit_summary.score:g}/100" in logged  # 응답의 최종 점수 = 로그의 종합 점수
    for part in ("종합 ", "A. 적합도", "B. 과거 이력", "C1 사법·수사 분야", "same_org"):
        assert part in logged
    assert "경쟁 강도" not in logged  # C는 12-03에 점수에서 뺐다
    assert "종합" not in res.reason_summary


async def test_progress_events_once_per_stage():
    _, _, events = await run_done()
    assert [e.stage for e in events] == [Stage.ELIGIBILITY, Stage.RFP_ANALYSIS, Stage.FITNESS]


async def test_verifier_mismatch_reworks_once_then_needs_check():
    res, runner, _ = await run("fx_forecast_reissue", verify_fail_keys={"LARGE_COMPANY:"}, verify_fail_times=2)
    assert runner.calls.count("judge_eligibility") == 2
    assert res.status is Status.WAITING_HUMAN


async def test_verifier_mismatch_fixed_on_rework():
    res, runner, _ = await run_done(verify_fail_keys={"LARGE_COMPANY:"}, verify_fail_times=1)
    assert runner.calls.count("judge_eligibility") == 2 and res.status is Status.DONE
    assert runner.last_kwargs["judge_eligibility"]["feedback"][0].key == "LARGE_COMPANY:"


async def test_no_candidates_skips_matcher():
    res, runner, _ = await run("fx_patent_research", no_bid_results=True)
    assert "match_similar" not in runner.calls and res.fitness.history.sample_size == 0


@pytest.mark.parametrize("outcome", ["FOUND", "EMPTY", "FAILED"])
async def test_service_r2_search_outcome_controls_matching(outcome, monkeypatch):
    """서비스 경로에서 R2 후보만 매칭에 쓰고, 빈 결과와 검색 실패는 매칭을 생략한다."""
    import workflow.graph as graph
    from agent.agents.fitness.output import DraftSimilarCase
    from agent.flow.flow import match_candidates
    from agent.sources.bid_results import BidResult, FixtureBidResultSource
    from rag.common import RetrievalError

    candidate = {
        "id": "R2:PAST:000:task_summary", "text": "과거 정보시스템 구축", "score": 0.2,
        "metadata": {"bid_no": "PAST", "bid_ord": "000", "title": "과거 사업",
                     "agency": "과거 기관", "posted_at": 20250101},
    }
    candidates = [candidate] if outcome == "FOUND" else []
    searched = []
    retrieval_error = (RetrievalError("R2", "config_error", "test unavailable").to_state()
                       if outcome == "FAILED" else None)

    def search_r2(state, **kwargs):
        searched.append(kwargs)
        return {"r2_candidates": candidates, "retrieval_status": {
            **state.get("retrieval_status", {}), "r2_candidates": {
                "outcome": outcome, "attempts": 1, "error": retrieval_error, "fallback": None}}}

    monkeypatch.setattr(graph, "search_r2_candidates", search_r2)
    # tests/conftest.py는 서비스 테스트에서 후보 인자를 버리므로 이 테스트만 실제 함수를 연결한다.
    monkeypatch.setattr(graph, "match_candidates", match_candidates)
    monkeypatch.setattr(graph, "get_r2_suitability_references", lambda state, **_kwargs: {
        "r2_suitability_references": [], "retrieval_status": {
            **state.get("retrieval_status", {}), "r2_suitability_references": {
                "outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}})

    runner = fake_for(DONE_FID)
    original_review_fitness = runner.review_fitness

    def review_fitness(**kwargs):
        draft = original_review_fitness(**kwargs)
        return draft.model_copy(update={"similar_cases": [
            DraftSimilarCase(bid_no=row.bid_no, why_similar=why) for row, why in kwargs["similar"]]})

    runner.review_fitness = review_fitness
    request = load_request(DONE_FID, DONE_SCREEN)
    agent = make_agent(runner)
    agent.bid_source = FixtureBidResultSource(rows=[BidResult(
        bid_no="PAST", name="과거 사업", org="과거 기관",
        posted_at=request.notice.posted_at.date().replace(year=2025),
        contract="경쟁", outcome="낙찰")])
    original_bid_search = agent.bid_source.search
    bid_searches = []

    def bid_search(**kwargs):
        rows = original_bid_search(**kwargs)
        bid_searches.append((kwargs, rows))
        return rows

    agent.bid_source.search = bid_search
    result = await agent.analyze(request)

    assert len(searched) == 1 and searched[0]["agency"] == (request.notice.demand_org or request.notice.org)
    assert result.status is Status.DONE and result.error is None
    assert result.stage is Stage.FITNESS and result.rfp_summary is not None and result.fitness is not None
    assert result.fit_summary is not None and result.meta.bid_result_queried_at is not None
    assert "review_fitness" in runner.calls
    assert len(bid_searches) == 1
    assert bid_searches[0][0]["before"] == request.notice.posted_at.date()
    assert [row.bid_no for row in bid_searches[0][1]] == ["PAST"]
    assert result.fitness.history.sample_size == (1 if outcome == "FOUND" else 0)
    if outcome == "FOUND":
        assert runner.calls.count("match_similar") == 1
        assert [row.bid_no for row in runner.last_kwargs["match_similar"]["candidates"]] == ["PAST"]
        assert runner.last_kwargs["match_similar"]["summaries"] == {"PAST": candidate["text"]}
        assert [row.bid_no for row, _ in runner.last_kwargs["review_fitness"]["similar"]] == ["PAST"]
        assert [case.bid_no for case in result.fitness.similar_cases] == ["PAST"]
    else:
        assert "match_similar" not in runner.calls
        assert runner.last_kwargs["review_fitness"]["similar"] == []
        assert result.fitness.similar_cases == []


async def test_resume_eligible_continues_from_rfp():
    first, _, _ = await run("fx_kimst_maint")
    runner = fake_for("fx_kimst_maint")
    req = ResumeRequest(request_id="r2", analyze_request=load_fixture_request("fx_kimst_maint"),
                        previous_result=first, human_review=review(HumanVerdict.ELIGIBLE))
    res = await make_agent(runner).resume(req)
    assert res.status is Status.DONE and res.eligibility.overall is Overall.ELIGIBLE
    assert "judge_eligibility" not in runner.calls
    assert res.eligibility.human_review.reviewer == "홍길동"
    assert all(c.verdict is Verdict.ELIGIBLE for c in res.eligibility.conditions)
    assert "담당자 자격 확인: 공고서 p.4 확인" in runner.last_kwargs["review_fitness"]["human_notes"]


async def test_resume_ineligible_exits_without_llm():
    first, _, _ = await run("fx_kimst_maint")
    runner = fake_for("fx_kimst_maint")
    req = ResumeRequest(request_id="r3", analyze_request=load_fixture_request("fx_kimst_maint"),
                        previous_result=first, human_review=review(HumanVerdict.INELIGIBLE, "중기간 지정 확인"))
    res = await make_agent(runner).resume(req)
    assert res.status is Status.EARLY_EXIT and runner.calls == []
    assert res.ai_opinion is AiOpinion.RECOMMEND_EXCLUDE


async def test_resume_unconfirmed_caps_opinion():
    first, _, _ = await run("fx_kimst_maint")
    req = ResumeRequest(request_id="r4", analyze_request=load_fixture_request("fx_kimst_maint"),
                        previous_result=first, human_review=review(HumanVerdict.UNCONFIRMED, None))
    res = await make_agent(fake_for("fx_kimst_maint", fitness_opinion="HIGH")).resume(req)
    assert res.status is Status.DONE and res.eligibility.unconfirmed and res.ai_opinion is AiOpinion.HOLD
    assert res.fit_summary.score_provisional is True  # 자격 미확정이면 잠정 점수


async def test_reanalyze_from_fitness_reuses_previous_sections():
    first, _, _ = await run_done()
    runner = fake_for("fx_forecast_reissue")
    req = ReanalyzeRequest(request_id="r5", analyze_request=load_request(DONE_FID, DONE_SCREEN),
                           previous_result=first, from_stage=Stage.FITNESS, reason="경쟁사 확인", requested_by="김팀장")
    res = await make_agent(runner).reanalyze(req)
    assert set(runner.calls) <= {"match_similar", "review_fitness", "summarize_fitness"}  # 적합도 단계 Agent만
    assert res.eligibility.model_dump() == first.eligibility.model_dump()
    assert res.rfp_summary.model_dump() == first.rfp_summary.model_dump()
    assert res.status is Status.DONE


async def test_reanalyze_with_missing_previous_section_fails_cleanly():
    first, _, _ = await run("fx_kimst_maint")  # rfp_summary None
    req = ReanalyzeRequest(request_id="r6", analyze_request=load_fixture_request("fx_kimst_maint"),
                           previous_result=first, from_stage=Stage.FITNESS, reason="x", requested_by="김팀장")
    res = await make_agent(fake_for("fx_kimst_maint")).reanalyze(req)
    assert res.status is Status.FAILED and res.error.code is ErrorCode.INVALID_REQUEST and not res.error.retryable


async def test_runner_exception_becomes_failed_with_partial_sections():
    res, _, _ = await run_done(raise_at="review_fitness")
    assert res.status is Status.FAILED and res.error.stage is Stage.FITNESS
    assert res.eligibility is not None and res.rfp_summary is not None and res.ai_opinion is None


async def test_result_assembly_error_becomes_failed(monkeypatch):
    import workflow.service as svc

    def boom(*a, **k):
        raise KeyError("x")

    monkeypatch.setattr(svc, "map_ai_opinion", boom)
    res, _, _ = await run_done()
    assert res.status is Status.FAILED and res.error.code is ErrorCode.INTERNAL_ERROR


async def test_missing_r3_reference_path_becomes_failed(monkeypatch):
    monkeypatch.delenv("R3_REFERENCE_PATH")  # 그래프는 R3 참고 JSON 없이 만들 수 없다 → 예외 대신 FAILED
    res, _, _ = await run_done()
    assert res.status is Status.FAILED and res.error.stage is Stage.ELIGIBILITY
    assert "reference_path" in res.error.message


async def test_result_carries_notice_info_and_attachment_urls():
    res, _, _ = await run_done()
    req = load_fixture_request("fx_forecast_reissue")
    assert res.notice.name == req.notice.name and res.notice.bid_no == req.notice.bid_no
    assert res.notice.org == (req.notice.demand_org or req.notice.org)
    assert [a.url for a in res.attachments] == [a.url for a in req.attachments]
    dumped = res.model_dump(mode="json")
    assert "request_id" not in dumped
    assert set(dumped["meta"]) == {"bid_result_queried_at"}


async def test_missing_evidence_triggers_one_rework():
    """자격 판정 Agent가 근거를 비우면 근거 누락으로 한 번 다시 시킨다 (근거 검증 Agent 실패와 별개)."""
    from contracts.schemas import ConditionItem
    from tests.fakes import FakeRunner
    from tests.helpers import make_agent

    class NoEvidenceFirst(FakeRunner):
        def judge_eligibility(self, **kw):
            draft = super().judge_eligibility(**kw)
            if kw["feedback"]:
                return draft
            conds = [c.model_copy(update={"evidence": None}) if c.item is ConditionItem.INDUSTRY else c
                     for c in draft.conditions]
            return draft.model_copy(update={"conditions": conds})

    runner = NoEvidenceFirst(DONE_FID)
    res = await make_agent(runner).analyze(load_request(DONE_FID, DONE_SCREEN))
    assert runner.calls.count("judge_eligibility") == 2
    assert [f.key for f in runner.last_kwargs["judge_eligibility"]["feedback"]] == ["INDUSTRY:"]
    assert res.status is Status.DONE


async def test_rework_keeps_rows_that_already_passed():
    """재작업은 실패한 행만 교체한다. 재작업 때 LLM이 통과했던 행의 인용을 망가뜨려도 이전 것을 유지."""
    from agent.agents.evidence import DraftEvidence
    from contracts.schemas import ConditionItem
    from tests.fakes import FakeRunner
    from tests.helpers import make_agent

    class BreaksOthersOnRework(FakeRunner):
        def judge_eligibility(self, **kw):
            draft = super().judge_eligibility(**kw)
            bad = DraftEvidence(source="NOTICE_DOC", file_id="f1", page=1, quote="원문에 전혀 없는 엉뚱한 문장입니다 정말로")
            if kw["feedback"]:  # 재작업: 대기업은 고치지만 업종 인용을 망가뜨림
                target = ConditionItem.INDUSTRY
            else:  # 1차: 대기업 인용이 틀림
                target = ConditionItem.LARGE_COMPANY
            conds = [c.model_copy(update={"evidence": bad}) if c.item is target else c for c in draft.conditions]
            return draft.model_copy(update={"conditions": conds})

    runner = BreaksOthersOnRework(DONE_FID)
    res = await make_agent(runner).analyze(load_request(DONE_FID, DONE_SCREEN))
    assert runner.calls.count("judge_eligibility") == 2
    assert res.status is Status.DONE and res.eligibility.overall is Overall.ELIGIBLE


async def test_budget_comes_from_api_not_llm():
    """API 금액이 있으면 LLM 금액(가짜 Runner는 10억)을 버리고, 금액 검증 실패로 재작업하지도 않는다."""
    res, runner, _ = await run_done(verify_fail_keys={"budget"}, verify_fail_times=1)
    notice = load_request(DONE_FID).notice
    assert notice.amount is not None
    assert res.rfp_summary.budget.amount == notice.amount + (notice.vat or 0)
    assert runner.calls.count("analyze_requirements") == 1


@pytest.mark.parametrize("verdict,status", [(Verdict.ELIGIBLE, Status.DONE), (Verdict.INELIGIBLE, Status.EARLY_EXIT)])
async def test_industry_uses_code_check_not_llm(verdict, status):
    """서버가 보낸 업종 코드 판정이 있으면 LLM의 업종 행은 버리고 검증·재작업도 하지 않는다."""
    from contracts.schemas import ConditionItem, IndustryCheck

    runner = fake_for(DONE_FID, verify_fail_keys={"INDUSTRY:"}, verify_fail_times=1)
    req = load_request(DONE_FID, DONE_SCREEN).model_copy(
        update={"industry_check": IndustryCheck(verdict=verdict, reason="코드 대조 결과")})
    res = await make_agent(runner).analyze(req, lambda e: None)
    row = next(c for c in res.eligibility.conditions if c.item is ConditionItem.INDUSTRY)
    assert row.verdict is verdict and row.doc_text == "코드 대조 결과"
    assert res.status is status
    assert runner.calls.count("judge_eligibility") == 1


async def test_self_notice_needs_check_rows_go_to_restriction_review():
    """자체공고에서 Agent가 대기업·중기간을 확인 필요로 남기면, 코드가 관련 문장을 뽑아 근거 검증 Agent에게 묻는다."""
    from contracts.schemas import ConditionItem
    from tests.fakes import FakeRunner
    from tests.helpers import make_agent

    class UnsureAgent(FakeRunner):
        def judge_eligibility(self, **kw):
            draft = super().judge_eligibility(**kw)
            conds = [c.model_copy(update={"verdict": "NEEDS_CHECK", "signal_codes": [], "evidence": None})
                     if c.item in (ConditionItem.LARGE_COMPANY, ConditionItem.SME_COMPETITION) else c
                     for c in draft.conditions]
            return draft.model_copy(update={"conditions": conds})

    from agent.flow.flow import FlowDeps, judge_eligibility

    runner = UnsureAgent("fx_kosaf_ismp")
    agent = make_agent(runner)
    req = load_request("fx_kosaf_ismp")
    deps = FlowDeps(runner=runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                    knowledge=agent.knowledge, progress=lambda *_: None)
    # signal_code는 응답 제외 필드라 서비스 결과(그래프 State 직렬화)에는 없다. 단계 함수 결과로 본다
    eligibility, _, _ = judge_eligibility(deps, req, [agent.doc_source.fetch(a) for a in req.attachments], [])
    assert "check_restrictions" in runner.calls
    lc = next(c for c in eligibility.conditions if c.item is ConditionItem.LARGE_COMPANY)
    # 장학재단 제안요청서의 '상호출자 … 모든 소프트웨어사업자의 참여가 가능' 문장은 제한이 아님 → 가능
    assert lc.verdict.value == "ELIGIBLE" and lc.signal_code == "가능-6"


async def test_ineligible_quote_that_fails_is_replaced_by_document_sentence():
    """복지행정 실제 실행: 불가 인용을 원문과 다르게 옮겨 대조 실패 → 문서 전체의 확실한 제한 문장으로 바꿔 불가 유지."""
    from agent.agents.evidence import DraftEvidence
    from contracts.schemas import ConditionItem
    from tests.fakes import FakeRunner
    from tests.helpers import make_agent

    class BadQuote(FakeRunner):
        def judge_eligibility(self, **kw):
            draft = super().judge_eligibility(**kw)
            conds = [c.model_copy(update={"evidence": DraftEvidence(source=c.evidence.source, file_id="f1", page=3,
                                                                   quote="대기업은 이 입찰에 못 들어옴")})
                     if c.item is ConditionItem.LARGE_COMPANY else c for c in draft.conditions]
            return draft.model_copy(update={"conditions": conds})

    runner = BadQuote("fx_edufine_pmo")
    res = await make_agent(runner).analyze(load_request("fx_edufine_pmo"))
    lc = next(c for c in res.eligibility.conditions if c.item is ConditionItem.LARGE_COMPANY)
    assert lc.verdict.value == "INELIGIBLE" and lc.evidence.verified and "참여할 수 없" in lc.evidence.quote.replace("  ", " ")
