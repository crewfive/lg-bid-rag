"""LLM 없이 고정 결과를 주는 Mock. 팀원 서버가 화면 연동을 먼저 개발할 때 쓴다."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from contracts.interface import BidReviewAgent, ProgressListener
from contracts.schemas import (
    AiOpinion,
    AnalysisResult,
    AnalyzeRequest,
    HumanVerdict,
    NoticeInfo,
    Overall,
    ProgressEvent,
    ReanalyzeRequest,
    ResumeRequest,
    Stage,
    Status,
)

KST = timezone(timedelta(hours=9))
_DONE = Path(__file__).parent / "analysis_result_done.json"
_MESSAGES = {
    Stage.ELIGIBILITY: "자격 확인 중",
    Stage.RFP_ANALYSIS: "제안요청서 분석 중",
    Stage.FITNESS: "적합도 검토 중",
}


def _done_template() -> AnalysisResult:
    return AnalysisResult.model_validate(json.loads(_DONE.read_text(encoding="utf-8")))


async def _emit(on_progress, request_id, notice_id, stages):
    if on_progress is None:
        return
    for stage in stages:
        await on_progress(
            ProgressEvent(
                request_id=request_id,
                notice_id=notice_id,
                stage=stage,
                message=_MESSAGES[stage],
                at=datetime.now(KST),
            )
        )


class MockBidReviewAgent(BidReviewAgent):
    async def analyze(
        self, request: AnalyzeRequest, on_progress: ProgressListener | None = None
    ) -> AnalysisResult:
        await _emit(on_progress, request.request_id, request.notice_id, list(Stage))
        return _done_template().model_copy(
            update={"notice_id": request.notice_id, "notice": NoticeInfo.from_notice(request.notice)}
        )

    async def resume(
        self, request: ResumeRequest, on_progress: ProgressListener | None = None
    ) -> AnalysisResult:
        notice_id = request.analyze_request.notice_id
        base = _done_template()
        if request.human_review.verdict is HumanVerdict.INELIGIBLE:
            elig = base.eligibility.model_copy(
                update={
                    "overall": Overall.INELIGIBLE,
                    "human_review": request.human_review,
                    "early_exit_reason": "담당자 판정: 참여 불가",
                }
            )
            return AnalysisResult(
                notice_id=notice_id,
                notice=NoticeInfo.from_notice(request.analyze_request.notice),
                status=Status.EARLY_EXIT,
                stage=Stage.ELIGIBILITY,
                ai_opinion=AiOpinion.RECOMMEND_EXCLUDE,
                reason_summary="담당자 판정: 참여 불가",
                attachments=base.attachments,
                eligibility=elig,
            )
        await _emit(on_progress, request.request_id, notice_id, [Stage.RFP_ANALYSIS, Stage.FITNESS])
        unconfirmed = request.human_review.verdict is HumanVerdict.UNCONFIRMED
        elig = base.eligibility.model_copy(
            update={"human_review": request.human_review, "unconfirmed": unconfirmed}
        )
        return base.model_copy(
            update={
                "notice_id": notice_id,
                "notice": NoticeInfo.from_notice(request.analyze_request.notice),
                "eligibility": elig,
                "ai_opinion": AiOpinion.HOLD if unconfirmed else base.ai_opinion,
            }
        )

    async def reanalyze(
        self, request: ReanalyzeRequest, on_progress: ProgressListener | None = None
    ) -> AnalysisResult:
        stages = list(Stage)[list(Stage).index(request.from_stage):]
        notice_id = request.analyze_request.notice_id
        await _emit(on_progress, request.request_id, notice_id, stages)
        return _done_template().model_copy(
            update={"notice_id": notice_id, "notice": NoticeInfo.from_notice(request.analyze_request.notice)}
        )
