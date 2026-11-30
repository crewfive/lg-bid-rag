"""에이전트 분석 Workflow API.

MVP(/analysis): 분석 요청 → (공고와 원문이 다르면) 확인 요청 판정 → 리포트
분석후결정(/decision): 재분석 요청 (최종 결정 저장은 main.py)
단계별확인(/dev): 더미 공고 분석
결과는 contracts.schemas.AnalysisResult 하나로 저장·응답한다.
"""

import logging

import requests
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from contracts.interface import BidReviewAgent
from contracts.schemas import (
    AnalysisResult,
    AnalyzeRequest,
    HumanVerdict,
    Mode,
    ReanalyzeRequest,
    RelatedNotice,
    ResumeRequest,
    Stage,
    Status,
)


from app.api_tags import (
    TAG_DECISION,
    TAG_DEV,
    TAG_MVP,
)
from app.schemas import (
    HumanReviewRequest,
    ReanalyzeRequestBody,
)
from app.services.agent_bridge import (
    RUNNING_WORKFLOW_STATUS,
    build_analyze_request,
    new_request_id,
    notice_id_for,
    related_notice_from_record,
    to_human_review,
)
from app.services.agent_runtime import get_agent, run_and_store
from app.services.collector import collect_real_notice_by_bid_no
from app.services.document_history import resolve_document
from app.services.history import trace_business_chain
from app.services.industry import get_bid_license_limits
from app.services.pipeline import prepare_real_notice
from app.services.rfp_info import load_rfp_info, needs_previous_rfp
from app.services.result_store import (
    find_agent_results_by_bid_no,
    get_agent_result,
    get_final_decision,
    get_human_review,
    list_agent_results,
    save_agent_result,
    save_human_review,
    update_agent_result_fields,
)

log = logging.getLogger(__name__)

router = APIRouter()


# =========================================================
# 공통
# =========================================================

def _record_or_404(
    result_key: str,
) -> dict:

    record = get_agent_result(result_key)

    if record is None:
        raise HTTPException(
            status_code=404,
            detail="저장된 분석 기록을 찾을 수 없습니다.",
        )

    return record


def _ensure_not_running(
    record: dict | None,
) -> None:
    """
    같은 공고를 동시에 두 번 호출하지 않는다.
    (인터페이스 v1 2장: API 서버가 보장)
    """

    if (
        record
        and record.get("workflow_status")
        in RUNNING_WORKFLOW_STATUS
    ):
        raise HTTPException(
            status_code=409,
            detail="이미 에이전트가 분석 중인 공고입니다.",
        )


def _stored_result(
    record: dict,
) -> AnalysisResult | None:

    if not record.get("result"):
        return None

    return AnalysisResult.model_validate(
        record["result"]
    )


def _stored_request(
    record: dict,
) -> AnalyzeRequest:

    return AnalyzeRequest.model_validate(
        record["analyze_request"]
    )


def _related_notices(
    previous_bid_nos: list[str],
) -> list[RelatedNotice]:
    """
    같은 사업의 이전 공고 중
    이미 분석한 공고만 넘긴다. (자격은 재사용하지 않고 참고만)
    """

    related = []

    for bid_no in previous_bid_nos:

        for result_key, record in find_agent_results_by_bid_no(bid_no):

            item = related_notice_from_record(
                result_key,
                record,
            )

            if item is not None:
                related.append(item)

    return related


def _start_analysis(
    request: AnalyzeRequest,
    bg: BackgroundTasks,
    agent: BidReviewAgent,
    *,
    business_id: str | None,
    source: str,
) -> dict:

    result_key = request.notice_id

    save_agent_result(
        result_key,
        {
            "bid_no": request.notice.bid_no,
            "bid_order": request.notice.bid_ord,
            "business_id": business_id,
            "source": source,
            "workflow_status": "analyzing",
            "progress": None,
            "error": None,
            "analyze_request": request.model_dump(mode="json"),
            "result": None,
        },
    )

    bg.add_task(
        run_and_store,
        result_key,
        lambda on_progress: agent.analyze(request, on_progress),
    )

    return {
        "accepted": True,
        "result_key": result_key,
        "request_id": request.request_id,
        "workflow_status": "analyzing",
    }


# =========================================================
# 분석 공고 목록
# =========================================================

@router.get(
    "/analysis/notices",
    tags=[TAG_MVP],
    summary="분석 공고 목록 조회",
)
def list_analyzed_notices(
    limit: int = 50,
    offset: int = 0,
):
    """
    분석을 요청한 공고 목록 (최근 수정 순).
    상세 리포트는 GET /analysis/notices/{bid_no}.
    """

    items = []

    for result_key, record, updated_at in list_agent_results(limit, offset):

        notice = (record.get("analyze_request") or {}).get("notice") or {}
        result = record.get("result") or {}
        progress = record.get("progress") or {}
        final_decision = get_final_decision(result_key)

        items.append({
            "result_key": result_key,
            "bid_no": record.get("bid_no"),
            "bid_order": record.get("bid_order"),
            "name": notice.get("name"),
            "org": notice.get("org"),
            "posted_at": notice.get("posted_at"),
            "deadline_at": notice.get("deadline_at"),
            "workflow_status": record.get("workflow_status"),
            # 분석 중이면 진행 단계, 끝났으면 마지막 단계
            "stage": progress.get("stage") or result.get("stage"),
            "status": result.get("status"),
            "ai_opinion": result.get("ai_opinion"),
            "reason_summary": result.get("reason_summary"),
            # 적합도 최종 점수 (DONE일 때만). 항목별 집계는 로그로만
            "score": (result.get("fit_summary") or {}).get("score"),
            "final_decision": (
                final_decision.get("decision")
                if final_decision
                else None
            ),
            "updated_at": updated_at,
        })

    return {
        "count": len(items),
        "items": items,
    }


# =========================================================
# 실제 나라장터 공고 분석 요청
# =========================================================

@router.post(
    "/analysis/notices/{bid_no}",
    status_code=202,
    tags=[TAG_MVP],
    summary="공고 분석 요청",
)
def analyze_notice(
    bid_no: str,
    bg: BackgroundTasks,
    mode: Mode = Mode.OPERATION,
    agent: BidReviewAgent = Depends(get_agent),
):
    """
    나라장터 공고를 조회 → 규칙 필터 → 에이전트 분석(백그라운드).

    규칙 필터에서 제외된 공고는 409.
    진행 상황과 결과는 GET /analysis/notices/{bid_no}로 확인한다.
    """

    log.info("[%s] 분석 요청 수신 (mode=%s)", bid_no, mode.value)

    try:
        notice = collect_real_notice_by_bid_no(bid_no)

        if notice is None:
            raise HTTPException(
                status_code=404,
                detail="공고를 찾을 수 없습니다.",
            )

        prepared = prepare_real_notice(notice)

    except RuntimeError as e:
        # G2B_API_KEY 미설정
        raise HTTPException(status_code=503, detail=str(e)) from e

    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"나라장터 조회 실패: {e}",
        ) from e

    log.info(
        "[%s] 공고 조회: %s / %s / 차수 %s / 공고종류 %s / 화면 대기업=%s 중기간=%s(%s) / 규칙 필터=%s flags=%s",
        bid_no,
        prepared.notice.title.strip(),
        prepared.notice.agency,
        prepared.notice.bid_order,
        prepared.notice.notice_kind,
        prepared.screen.large_company_allowed,
        prepared.screen.middle_market_product,
        prepared.screen.query_status,
        prepared.filter.decision,
        prepared.filter.flags,
    )

    if not prepared.agent_required:
        log.info(
            "[%s] 규칙 필터 제외 → 분석하지 않음: %s",
            bid_no,
            [hit.rule_id for hit in prepared.filter.hard_exclusions],
        )
        raise HTTPException(
            status_code=409,
            detail={
                "message": "규칙 필터에서 제외된 공고입니다.",
                "hard_exclusions": [
                    hit.model_dump()
                    for hit in prepared.filter.hard_exclusions
                ],
            },
        )

    notice = prepared.notice

    _ensure_not_running(
        get_agent_result(
            notice_id_for(notice.bid_no, notice.bid_order)
        )
    )

    # 아래 조회는 실패해도 분석은 진행한다.
    business = trace_business_chain(notice)

    try:
        license_limits = get_bid_license_limits(
            bid_no=notice.bid_no,
            bid_order=notice.bid_order or "000",
        )

    except Exception as e:
        log.warning("[%s] 면허제한 조회 실패: %s", bid_no, e)
        license_limits = None

    # 제안요청정보 파일(수집해 둔 것, INCLUDE_RFP_INFO=1일 때만). 평가 모드면 분석 차수 게시일 이후 등록 파일은 뺀다.
    rfp_info = load_rfp_info(notice.bid_no, mode, prepared.notice.notice_date)

    # 현재 공고에 RFP가 없으면 이전 공고의 RFP를 함께 넘긴다.
    # 단 '받음' 상태의 제안요청정보가 들어가면 가져오지 않는다(받음(대체)만 있으면 원본대로 가져온다).
    fallback_rfp = None

    if needs_previous_rfp(notice, rfp_info):

        try:
            resolved = resolve_document(notice, "rfp")

        except Exception:
            resolved = {"found": False}

        if (
            resolved["found"]
            and resolved["source_relation"] != "current"
        ):
            fallback_rfp = resolved

    try:
        request = build_analyze_request(
            prepared,
            request_id=new_request_id("analyze"),
            mode=mode,
            business_id=(
                business.get("business_id")
                if business.get("resolved")
                else None
            ),
            license_limits=license_limits,
            fallback_rfp=fallback_rfp,
            related_notices=_related_notices(
                business.get("chain", [])[1:]
            ),
            rfp_info=rfp_info,
        )

    except ValueError as e:
        log.warning("[%s] 에이전트 입력 변환 실패: %s", bid_no, e)
        raise HTTPException(status_code=422, detail=str(e)) from e

    log.info(
        "[%s] 에이전트 입력 생성: 사업 묶음=%s(resolved=%s) 면허제한 %s건 이전 공고 RFP=%s 관련 공고 %d건 "
        "화면값=%s 첨부=%s",
        bid_no,
        business.get("business_id"),
        business.get("resolved"),
        len(license_limits) if license_limits is not None else "조회 실패",
        fallback_rfp.get("source_bid_no") if fallback_rfp else None,
        len(request.related_notices),
        request.screen_values.model_dump(mode="json"),
        [a.file_name for a in request.attachments],
    )

    return _start_analysis(
        request,
        bg,
        agent,
        business_id=business.get("business_id"),
        source="g2b",
    )


# =========================================================
# 분석 리포트 상세
# =========================================================

@router.get(
    "/analysis/notices/{bid_no}",
    tags=[TAG_MVP],
    summary="분석 리포트 상세 조회",
)
def read_agent_result(
    bid_no: str,
    bid_order: str = "000",
):
    """
    result: AnalysisResult (분석 중이면 null)
    progress: 분석 중일 때 마지막 진행 단계
    """

    result_key = notice_id_for(bid_no, bid_order)
    record = _record_or_404(result_key)

    return {
        "success": True,
        "result_key": result_key,
        "business_id": record.get("business_id"),
        "workflow_status": record.get("workflow_status"),
        "progress": record.get("progress"),
        "error": record.get("error"),
        "result": record.get("result"),
        "human_review": get_human_review(result_key),
        "final_decision": get_final_decision(result_key),
    }


# =========================================================
# 확인 요청 판정 (담당자) → 바로 재개
# =========================================================

@router.post(
    "/analysis/notices/{bid_no}/human-review",
    tags=[TAG_MVP],
    summary="확인 요청 판정 (참여 가능 / 불가 / 보류)",
)
def receive_human_review(
    bid_no: str,
    review: HumanReviewRequest,
    bg: BackgroundTasks,
    bid_order: str = "000",
    agent: BidReviewAgent = Depends(get_agent),
):
    """
    공고와 원문이 달라 멈춘 공고(WAITING_HUMAN)에 담당자가 판정한다.

    continue → 참여 가능. 제안요청서 분석부터 바로 이어서 분석 (백그라운드)
    exclude  → 참여 불가. LLM 없이 바로 조기 종료(EARLY_EXIT) 결과 저장
    hold     → 계속 대기
    """

    result_key = notice_id_for(bid_no, bid_order)
    record = _record_or_404(result_key)
    _ensure_not_running(record)

    previous = _stored_result(record)

    if (
        previous is None
        or previous.status is not Status.WAITING_HUMAN
    ):
        raise HTTPException(
            status_code=409,
            detail="사람 확인 대기(WAITING_HUMAN) 상태인 공고만 판정할 수 있습니다.",
        )

    review_data = review.model_dump()
    review_data["bid_no"] = bid_no
    review_data["bid_order"] = bid_order

    save_human_review(result_key, review_data)

    log.info(
        "[%s] 담당자 판정: %s (검토자=%s, 사유=%s)",
        result_key,
        review.decision,
        review.reviewer,
        review.reason,
    )

    if review.decision == "hold":
        return {
            "success": True,
            "message": "판정을 보류로 저장했습니다.",
            "result_key": result_key,
            "human_decision": review.decision,
            "workflow_status": record.get("workflow_status"),
            "next_action": "wait",
        }

    verdict = (
        HumanVerdict.ELIGIBLE
        if review.decision == "continue"
        else HumanVerdict.INELIGIBLE
    )

    resume_request = ResumeRequest(
        request_id=new_request_id("resume"),
        analyze_request=_stored_request(record),
        previous_result=previous,
        human_review=to_human_review(review, verdict),
    )

    update_agent_result_fields(
        result_key,
        workflow_status="resumed",
    )

    bg.add_task(
        run_and_store,
        result_key,
        lambda on_progress: agent.resume(resume_request, on_progress),
    )

    return {
        "success": True,
        "message": (
            "제안요청서 분석부터 이어서 분석합니다."
            if verdict is HumanVerdict.ELIGIBLE
            else "참여 불가로 분석을 종료합니다."
        ),
        "result_key": result_key,
        "request_id": resume_request.request_id,
        "human_decision": review.decision,
        "workflow_status": "resumed",
        "next_action": (
            "resume"
            if verdict is HumanVerdict.ELIGIBLE
            else "stop"
        ),
    }


# =========================================================
# 재분석 요청
# =========================================================

@router.post(
    "/decision/notices/{bid_no}/reanalyze",
    status_code=202,
    tags=[TAG_DECISION],
    summary="재분석 요청",
)
def reanalyze_notice(
    bid_no: str,
    body: ReanalyzeRequestBody,
    bg: BackgroundTasks,
    bid_order: str = "000",
    agent: BidReviewAgent = Depends(get_agent),
):
    """
    지정 단계(from_stage)부터 다시 분석한다.
    이전 단계 결과는 저장된 직전 결과에서 가져온다.
    """

    result_key = notice_id_for(bid_no, bid_order)
    record = _record_or_404(result_key)
    _ensure_not_running(record)

    previous = _stored_result(record)

    if previous is None:
        raise HTTPException(
            status_code=409,
            detail="이전 분석 결과가 없습니다.",
        )

    reanalyze_request = ReanalyzeRequest(
        request_id=new_request_id("reanalyze"),
        analyze_request=_stored_request(record),
        previous_result=previous,
        from_stage=Stage(body.from_stage),
        reason=body.reason,
        requested_by=body.requested_by,
    )

    update_agent_result_fields(
        result_key,
        workflow_status="reanalyzing",
    )

    log.info(
        "[%s] 재분석 요청: %s부터 (요청자=%s, 사유=%s)",
        result_key,
        body.from_stage,
        body.requested_by,
        body.reason,
    )

    bg.add_task(
        run_and_store,
        result_key,
        lambda on_progress: agent.reanalyze(reanalyze_request, on_progress),
    )

    return {
        "accepted": True,
        "result_key": result_key,
        "request_id": reanalyze_request.request_id,
        "workflow_status": "reanalyzing",
    }
