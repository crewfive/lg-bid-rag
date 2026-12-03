"""CrewBidReviewAgent: BidReviewAgent 구현. LangGraph 실행, resume/reanalyze 준비, 예외 → FAILED 변환."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from agent.agents.runner import AgentRunner
from agent.config import get_settings
from agent.flow.assemble import build_fit_summary, build_notice_info, fitness_reason_summary, map_ai_opinion
from agent.flow.score import MIN_SAMPLES, Score, compute_score, score_log_lines
from agent.flow.flow import FlowDeps, ReviewState
from rag.workflow import WorkflowState, build_graph, build_initial_state
from rag.workflow.graph import WorkflowNodeError
from rag.workflow.result_adapter import to_review_state
from contracts.interface import BidReviewAgent, ProgressListener
from agent.knowledge.loader import get_knowledge
from agent.knowledge.models import Knowledge
from contracts.schemas import (
    AgentError,
    AiOpinion,
    AnalysisResult,
    AnalyzeRequest,
    Condition,
    Eligibility,
    ErrorCode,
    Evidence,
    EvidenceSource,
    HumanReview,
    HumanVerdict,
    Meta,
    NoticeInfo,
    Overall,
    ProgressEvent,
    ReanalyzeRequest,
    ResumeRequest,
    Stage,
    Status,
    Verdict,
)
from agent.sources.bid_results import BidResultError, BidResultSource, FixtureBidResultSource, load_bid_results
from agent.sources.documents import DocumentSource

log = logging.getLogger(__name__)
KST = timezone(timedelta(hours=9))


class InvalidRequest(ValueError):
    pass


class LLMOutputError(RuntimeError):
    """LLM 출력이 Draft 모델로 검증되지 않음 (재시도 후에도)."""


def _now() -> datetime:
    return datetime.now(KST)


def _error_for(exc: BaseException, stage: Stage) -> AgentError:
    name = f"{type(exc).__module__}.{type(exc).__name__}".lower()
    if isinstance(exc, InvalidRequest):
        return AgentError(code=ErrorCode.INVALID_REQUEST, message=str(exc), stage=stage, retryable=False)
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timeout" in name:
        return AgentError(code=ErrorCode.LLM_TIMEOUT, message=f"{stage.value} 단계에서 LLM 응답 시간 초과", stage=stage, retryable=True)
    if isinstance(exc, BidResultError):
        return AgentError(code=ErrorCode.EXTERNAL_API_ERROR, message=str(exc), stage=stage, retryable=True)
    if isinstance(exc, LLMOutputError) or any(k in name for k in ("openai", "litellm", "llm")):
        return AgentError(code=ErrorCode.LLM_ERROR, message=f"{stage.value} 단계 LLM 오류: {exc}", stage=stage, retryable=True)
    return AgentError(code=ErrorCode.INTERNAL_ERROR, message=f"{type(exc).__name__}: {exc}", stage=stage, retryable=False)


def _human_notes(review: HumanReview | None = None, req: ReanalyzeRequest | None = None) -> list[str]:
    notes = []
    if review:
        if review.reason:
            notes.append(f"담당자 자격 확인: {review.reason}")
        if review.supplement:
            notes.append(f"담당자 보완 정보: {review.supplement}")
    if req:
        notes.append(f"재분석 요청 사유: {req.reason}")
    return notes


def _human_evidence(review: HumanReview) -> Evidence:
    return Evidence(source=EvidenceSource.HUMAN, quote=review.reason, label="담당자 판정", verified=True)


def _apply_human_review(prev: Eligibility, review: HumanReview) -> Eligibility:
    """resume: 담당자 판정을 자격 확인 결과에 반영 (인터페이스 v1 5-1)."""
    if review.verdict is HumanVerdict.UNCONFIRMED:
        return prev.model_copy(update={"unconfirmed": True, "human_review": review})
    target = Verdict.ELIGIBLE if review.verdict is HumanVerdict.ELIGIBLE else Verdict.INELIGIBLE
    conditions: list[Condition] = []
    for c in prev.conditions:
        if c.verdict is Verdict.NEEDS_CHECK:
            c = c.model_copy(update={"verdict": target, "evidence": _human_evidence(review)})
        elif c.verdict is Verdict.PENDING:
            if target is Verdict.ELIGIBLE:
                c = c.model_copy(update={"verdict": Verdict.ELIGIBLE, "evidence": _human_evidence(review)})
            else:
                c = c.model_copy(update={"verdict": Verdict.SKIPPED})
        conditions.append(c)
    overall = Overall.ELIGIBLE if target is Verdict.ELIGIBLE else Overall.INELIGIBLE
    return prev.model_copy(
        update={
            "overall": overall,
            "conditions": conditions,
            "human_review": review,
            "waiting_reason": None,
            "early_exit_reason": f"담당자 판정: 참여 불가 ({review.reason})" if overall is Overall.INELIGIBLE else None,
        }
    )


def _log_run(notice_id: str, state: WorkflowState) -> None:
    """그래프는 첨부 파싱·검색 결과를 로그에 남기지 않아 한 번에 남긴다(기존 Flow의 파싱 로그 + 검색 단계별 결과)."""
    docs = state.get("documents", [])
    log.info("[%s] 첨부 %d건 파싱%s", notice_id, len(docs), "".join(
        f"\n  - {d.file_id} [{d.kind.value}] {d.file_name}: "
        + (f"성공, {'쪽' if d.unit == 'page' else '구간'} {len(d.pages)}개" if d.ok else f"실패 ({d.fail_reason})")
        for d in docs))
    log.info("[%s] 검색 결과 %s", notice_id, {k: v.get("outcome") for k, v in state.get("retrieval_status", {}).items()})


class CrewBidReviewAgent(BidReviewAgent):
    def __init__(
        self,
        runner: AgentRunner | None = None,
        doc_source: DocumentSource | None = None,
        bid_source: BidResultSource | None = None,
        knowledge: Knowledge | None = None,
    ):
        if runner is None:
            from agent.agents.chain_runner import ChainAgentRunner

            runner = ChainAgentRunner()  # CrewAI runner와 회귀 비교 결과: docs/measurement/runner_regression/랭체인회귀테스트결과.md
        self.runner = runner
        if doc_source is None:
            raise ValueError("doc_source가 필요합니다 (서버는 G2BDocumentSource, 테스트는 tests.fixtures.FixtureDocumentSource)")
        self.doc_source = doc_source
        self.settings = get_settings()
        s = self.settings
        self.bid_source = bid_source or FixtureBidResultSource(
            rows=load_bid_results(s.bid_results_xlsx, s.bid_results_csv) if s.bid_results_xlsx else None)
        self.knowledge = knowledge or get_knowledge()

    # ------------------------------------------------------------ public

    async def analyze(self, request: AnalyzeRequest, on_progress: ProgressListener | None = None) -> AnalysisResult:
        return await self._run(request.request_id, build_initial_state(request), on_progress)

    async def resume(self, request: ResumeRequest, on_progress: ProgressListener | None = None) -> AnalysisResult:
        prev = request.previous_result
        req = request.analyze_request
        if prev.eligibility is None:
            return self._invalid(request.request_id, req, prev, "previous_result.eligibility가 없습니다", Stage.ELIGIBILITY)
        review = request.human_review
        if review.verdict is not HumanVerdict.UNCONFIRMED and not review.reason:
            return self._invalid(request.request_id, req, prev, "ELIGIBLE/INELIGIBLE 판정에는 reason이 필요합니다", Stage.ELIGIBILITY)
        eligibility = _apply_human_review(prev.eligibility, review)
        if eligibility.overall is Overall.INELIGIBLE:
            return AnalysisResult(
                notice_id=req.notice_id, notice=NoticeInfo.from_notice(req.notice), status=Status.EARLY_EXIT,
                stage=Stage.ELIGIBILITY, ai_opinion=AiOpinion.RECOMMEND_EXCLUDE,
                reason_summary=eligibility.early_exit_reason, attachments=prev.attachments,
                eligibility=eligibility, meta=self._meta(_now(), False),
            )
        state = build_initial_state(req, entry_stage=Stage.RFP_ANALYSIS, eligibility=eligibility,
                                    human_notes=_human_notes(review=review))
        return await self._run(request.request_id, state, on_progress)

    async def reanalyze(self, request: ReanalyzeRequest, on_progress: ProgressListener | None = None) -> AnalysisResult:
        prev = request.previous_result
        req = request.analyze_request
        stage = request.from_stage
        notes = _human_notes(review=prev.eligibility.human_review if prev.eligibility else None, req=request)
        if stage is Stage.ELIGIBILITY:
            state = build_initial_state(req, entry_stage=stage, human_notes=notes)
            return await self._run(request.request_id, state, on_progress)
        elig = prev.eligibility
        if elig is None or not (elig.overall is Overall.ELIGIBLE or elig.unconfirmed):
            return self._invalid(request.request_id, req, prev, f"{stage.value}부터 재분석하려면 자격 확인을 통과한 이전 결과가 필요합니다", stage)
        if stage is Stage.FITNESS and prev.rfp_summary is None:
            return self._invalid(request.request_id, req, prev, "FITNESS부터 재분석하려면 이전 rfp_summary가 필요합니다", stage)
        state = build_initial_state(req, entry_stage=stage, previous_result=prev, human_notes=notes)
        return await self._run(request.request_id, state, on_progress)

    # ------------------------------------------------------------ internals

    def _meta(self, started: datetime, queried: bool) -> Meta:
        finished = _now()
        log.info("[meta] started_at=%s finished_at=%s criteria_version=%s eligibility_rules_version=%s",
                 started.isoformat(), finished.isoformat(), self.knowledge.criteria_version,
                 self.knowledge.eligibility_version)
        return Meta(bid_result_queried_at=finished if queried else None)

    def _invalid(self, request_id, req: AnalyzeRequest, prev: AnalysisResult, message: str, stage: Stage) -> AnalysisResult:
        return AnalysisResult(
            notice_id=req.notice_id, notice=NoticeInfo.from_notice(req.notice), status=Status.FAILED, stage=stage,
            attachments=prev.attachments, eligibility=prev.eligibility, rfp_summary=prev.rfp_summary,
            error=_error_for(InvalidRequest(message), stage), meta=self._meta(_now(), False),
        )

    async def _run(self, request_id: str, state: WorkflowState, on_progress: ProgressListener | None) -> AnalysisResult:
        loop = asyncio.get_running_loop()
        started = _now()
        req = state["request"]

        def progress(stage: Stage, message: str) -> None:
            if on_progress is None:
                return
            event = ProgressEvent(request_id=request_id, notice_id=req.notice_id, stage=stage, message=message, at=_now())
            try:
                asyncio.run_coroutine_threadsafe(on_progress(event), loop).result(timeout=10)
            except Exception:  # 이벤트는 화면 표시용. 실패해도 분석은 계속
                log.exception("progress listener failed")

        log.info("[%s] 분석 시작 request_id=%s 진입 단계=%s 모드=%s 공고=%s (%s, %s/%s) 첨부 %d건",
                 req.notice_id, request_id, state["entry_stage"].value, req.mode.value, req.notice.name.strip(),
                 req.notice.org, req.notice.notice_kind.value, req.notice.notice_type.value, len(req.attachments))
        deps = FlowDeps(runner=self.runner, doc_source=self.doc_source, bid_source=self.bid_source,
                        knowledge=self.knowledge, progress=progress, rework_limit=self.settings.rework_limit)
        last: WorkflowState = state

        def run_graph() -> None:
            # invoke는 실패하면 중간 State를 버린다. 실패 결과에도 이미 끝난 단계(자격·RFP)를 담으려고 stream으로 돈다
            nonlocal last
            graph = build_graph(deps, reference_path=self.settings.r3_reference_path,
                                r2_reference_path=self.settings.r2_reference_path)
            for last in graph.stream(state, stream_mode="values"):
                pass

        try:
            await asyncio.to_thread(run_graph)
            result = self._result(request_id, to_review_state(last), started, None)
        except Exception as exc:  # 예외는 던지지 않고 FAILED로 반환 (인터페이스 v1 2장)
            stage = exc.stage if isinstance(exc, WorkflowNodeError) else Stage(last.get("stage", state["entry_stage"]))
            cause = exc.cause if isinstance(exc, WorkflowNodeError) else exc  # 원인 예외로 기존 오류 분류
            log.exception("[%s] 분석 실패 (단계=%s)", req.notice_id, stage.value)
            error = _error_for(cause, stage)
            failed = to_review_state({**last, "status": Status.FAILED, "stage": stage, "error": error})
            result = self._result(request_id, failed, started, error)
        _log_run(req.notice_id, last)
        log.info("[%s] 분석 종료 status=%s stage=%s ai_opinion=%s 소요 %.1f초 | %s", req.notice_id, result.status.value,
                 result.stage.value, result.ai_opinion.value if result.ai_opinion else None,
                 (_now() - started).total_seconds(), result.reason_summary or (result.error.message if result.error else ""))
        return result

    def _result(self, request_id: str, s: ReviewState, started: datetime, error: AgentError | None) -> AnalysisResult:
        urls = {a.file_id: a.url for a in s.request.attachments}
        base = dict(
            notice_id=s.request.notice_id, notice=build_notice_info(s.request.notice, s.rfp_summary),
            attachments=[d.to_result(urls.get(d.file_id)) for d in s.documents],
            eligibility=s.eligibility, meta=self._meta(started, s.bid_result_queried),
        )
        if error is not None:
            return AnalysisResult(**base, status=Status.FAILED, stage=error.stage or s.stage,
                                  rfp_summary=s.rfp_summary, fitness=s.fitness, error=error)
        elig = s.eligibility
        if s.outcome is Status.EARLY_EXIT:
            return AnalysisResult(**base, status=Status.EARLY_EXIT, stage=Stage.ELIGIBILITY,
                                  ai_opinion=AiOpinion.RECOMMEND_EXCLUDE, reason_summary=elig.early_exit_reason)
        if s.outcome is Status.WAITING_HUMAN:
            return AnalysisResult(**base, status=Status.WAITING_HUMAN, stage=Stage.ELIGIBILITY,
                                  ai_opinion=AiOpinion.HOLD, reason_summary=elig.waiting_reason)
        score = self._log_score(request_id, s)
        fit_summary = build_fit_summary(s.fitness, self.knowledge.criteria, self.knowledge.project_cases,
                                        min_samples=MIN_SAMPLES)
        return AnalysisResult(
            **base, status=Status.DONE, stage=Stage.FITNESS,
            ai_opinion=map_ai_opinion(elig.overall, s.fitness.opinion, elig.unconfirmed),
            reason_summary=fitness_reason_summary(s.fitness, elig.unconfirmed),
            rfp_summary=s.rfp_summary, fitness=s.fitness,
            fit_summary=fit_summary.model_copy(update={"score": score.total, "score_provisional": score.provisional}),
            questions=s.questions,
        )

    def _log_score(self, request_id: str, s: ReviewState) -> Score:
        """종합 점수를 계산해 돌려준다. 항목별 집계(A/B/C)는 응답에 넣지 않고 로그로만 남긴다."""
        elig = s.eligibility
        score = compute_score(s.fitness.criteria, s.fitness.history, s.fitness.competition,
                              provisional=elig.unconfirmed or elig.overall is not Overall.ELIGIBLE)
        head = f"[score] request_id={request_id} notice_id={s.request.notice_id}"
        log.info("%s\n%s", head, "\n".join(score_log_lines(score)))
        log.debug("%s json=%s", head, score.model_dump_json())
        return score
