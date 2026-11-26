from datetime import datetime

from agent.mock import MockBidReviewAgent
from contracts.schemas import (
    AnalyzeRequest,
    HumanReview,
    HumanVerdict,
    ResumeRequest,
    Stage,
    Status,
)
from tests.helpers import load


async def test_mock_analyze_returns_done_and_emits_progress():
    events = []

    async def on_progress(e):
        events.append(e)

    req = AnalyzeRequest.model_validate(load("analyze_request.json"))
    res = await MockBidReviewAgent().analyze(req, on_progress)
    assert res.status is Status.DONE and res.notice_id == req.notice_id
    assert res.notice.name == req.notice.name and res.notice.bid_no == req.notice.bid_no
    assert [e.stage for e in events] == [Stage.ELIGIBILITY, Stage.RFP_ANALYSIS, Stage.FITNESS]


async def test_mock_resume_ineligible_exits():
    req = AnalyzeRequest.model_validate(load("analyze_request.json"))
    agent = MockBidReviewAgent()
    prev = await agent.analyze(req)
    res = await agent.resume(
        ResumeRequest(
            request_id="r2",
            analyze_request=req,
            previous_result=prev,
            human_review=HumanReview(
                verdict=HumanVerdict.INELIGIBLE, reason="x", reviewed_at=datetime.now()
            ),
        )
    )
    assert res.status is Status.EARLY_EXIT and res.rfp_summary is None


async def test_mock_fit_summary_matches_builder():
    from agent.flow.assemble import build_fit_summary
    from agent.flow.score import MIN_SAMPLES
    from agent.knowledge.loader import get_knowledge

    req = AnalyzeRequest.model_validate(load("analyze_request.json"))
    res = await MockBidReviewAgent().analyze(req)
    k = get_knowledge()
    assert res.fit_summary == build_fit_summary(res.fitness, k.criteria, k.project_cases, min_samples=MIN_SAMPLES)
