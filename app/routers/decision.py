"""분석후결정(/decision): 담당자 최종 결정 저장, 재분석 요청."""

import logging
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from contracts.interface import BidReviewAgent
from contracts.schemas import ReanalyzeRequest, Stage
from app.api_tags import TAG_DECISION
from app.routers.analysis import _ensure_not_running, _record_or_404, _stored_request, _stored_result
from app.schemas import FinalDecisionRequest, ReanalyzeRequestBody
from app.services.agent_bridge import KST, new_request_id, notice_id_for
from app.services.agent_runtime import get_agent, run_and_store
from app.services.result_store import get_agent_result, save_final_decision, update_agent_result_fields

log = logging.getLogger(__name__)

# Swagger에서 최종 결정 → 재분석 순서로 보인다
router = APIRouter(prefix="/decision", tags=[TAG_DECISION])


# =========================================================
# 최종 Human 결정 저장
# =========================================================

@router.post(
    "/notices/{bid_no}",
    summary="담당자 최종 결정 저장",
)
def receive_final_decision(
    bid_no: str,
    decision: FinalDecisionRequest,
    bid_order: str = "000",
):
    """
    Agent 분석 및 1차 의견을 바탕으로
    담당자/팀장의 최종 결정을 저장한다.

    proceed
        → 정밀 검토 진행

    hold
        → 최종 판단 보류

    exclude
        → 최종 검토 대상에서 제외
    """

    # --------------------------------
    # 공고 + 차수 기준 Key
    # --------------------------------

    result_key = (
        f"{bid_no}:{bid_order}"
    )

    # --------------------------------
    # Agent 결과 존재 확인
    # --------------------------------

    agent_result = get_agent_result(
        result_key
    )

    if agent_result is None:
        raise HTTPException(
            status_code=404,
            detail=(
                "저장된 Agent 분석 결과를 "
                "찾을 수 없습니다."
            ),
        )

    # --------------------------------
    # 최종 결정 데이터 구성
    # --------------------------------

    decision_data = (
        decision.model_dump()
    )

    decision_data[
        "bid_no"
    ] = bid_no

    decision_data[
        "bid_order"
    ] = bid_order

    decision_data[
        "business_id"
    ] = agent_result.get(
        "business_id"
    )

    # 결정 시각 (KST)
    decision_data[
        "decided_at"
    ] = datetime.now(KST).isoformat()

    # --------------------------------
    # 최종 결정 저장
    # --------------------------------

    save_final_decision(
        result_key,
        decision_data,
    )

    # --------------------------------
    # 결정에 따른 최종 상태
    # --------------------------------

    if decision.decision == "proceed":

        workflow_status = (
            "final_proceed"
        )

        next_action = (
            "detailed_review"
        )

    elif decision.decision == "exclude":

        workflow_status = (
            "final_excluded"
        )

        next_action = (
            "stop"
        )

    else:

        workflow_status = (
            "final_hold"
        )

        next_action = (
            "wait"
        )

    # --------------------------------
    # Agent 결과의 Workflow 상태 갱신
    # --------------------------------

    update_agent_result_fields(
        result_key,
        workflow_status=workflow_status,
        next_stage=None,
    )

    # --------------------------------
    # 응답
    # --------------------------------

    return {
        "success": True,

        "message":
            "최종 Human 결정을 "
            "정상적으로 저장했습니다.",

        "result_key":
            result_key,

        "bid_no":
            bid_no,

        "bid_order":
            bid_order,

        "business_id":
            agent_result.get(
                "business_id"
            ),

        "final_decision":
            decision.decision,

        "decided_by":
            decision.decided_by,

        "decided_at":
            decision_data["decided_at"],

        "workflow_status":
            workflow_status,

        "next_action":
            next_action,
    }


# =========================================================
# 재분석 요청
# =========================================================

@router.post(
    "/notices/{bid_no}/reanalyze",
    status_code=202,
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
