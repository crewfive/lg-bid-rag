"""자동수집(/batch): 기간을 정해 공고를 수집하고 규칙 필터에 건다."""

from fastapi import APIRouter, HTTPException

from app.api_tags import TAG_BATCH
from app.schemas import PreparedNotice
from app.services.collector import collect_mock_notices, collect_real_notice_models
from app.services.pipeline import prepare_notice, prepare_real_notice

router = APIRouter(prefix="/batch", tags=[TAG_BATCH])


# --------------------------------
# 2. Mock 공고 수집
# --------------------------------

@router.post(
    "/collect/mock",
    summary="Mock 공고 수집",
)
def collect_mock():

    notices = collect_mock_notices()

    return {
        "count": len(notices),
        "notices": [
            notice.model_dump()
            for notice in notices
        ],
    }


# --------------------------------
# 3. 실제 나라장터 공고 수집
# --------------------------------

@router.post(
    "/collect/real",
    summary="나라장터 공고 수집 (기간)",
)
def collect_real(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
):
    """
    실제 나라장터 용역 공고를 수집한다.

    begin_dt / end_dt 형식:
    YYYYMMDDHHMM

    예:
    202610010000
    202610012359
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    return {
        "count": len(notices),
        "notices": [
            notice.model_dump()
            for notice in notices
        ],
    }


# --------------------------------
# 10. Mock 공고 Pipeline
# --------------------------------

@router.post(
    "/notices/{bid_no}/prepare",
    summary="Mock 공고 규칙 필터",
    response_model=PreparedNotice,
)
def prepare(
    bid_no: str,
):

    result = prepare_notice(
        bid_no
    )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    return result


# --------------------------------
# 11. 실제 나라장터 Pipeline
# --------------------------------

@router.post(
    "/pipeline/real",
    summary="나라장터 수집 + 규칙 필터",
)
def run_real_pipeline(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 1,
):
    """
    실제 나라장터 공고를 수집한 뒤

    1차 필터
    → 필요 시 화면 조회
    → 2차 필터

    순서로 처리한다.
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    results = []

    for notice in notices:

        prepared = prepare_real_notice(
            notice
        )

        results.append(
            prepared.model_dump()
        )

    return {
        "count": len(results),
        "items": results,
    }


# --------------------------------
# 12. Agent 전달 대상 실제 공고
# --------------------------------

@router.post(
    "/pipeline/real/agent-ready",
    summary="규칙 필터 통과 공고 목록",
)
def get_agent_ready_notices(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
):
    """
    실제 나라장터 공고를 수집하고
    규칙 기반 필터링을 수행한 뒤,
    Agent 분석이 필요한 공고만 반환한다.

    agent_required == True 인 공고만 반환
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    agent_ready = []

    for notice in notices:

        prepared = prepare_real_notice(
            notice
        )

        if prepared.agent_required:

            agent_ready.append(
                prepared.model_dump()
            )

    return {
        "collected_count":
            len(notices),

        "agent_ready_count":
            len(agent_ready),

        "items":
            agent_ready,
    }


# --------------------------------
# 14. Mock 통과 공고
# --------------------------------

@router.get(
    "/notices/passed",
    summary="Mock 규칙 필터 통과 공고",
)
def passed_notices():

    results = []

    for notice in collect_mock_notices():

        prepared = prepare_notice(
            notice.bid_no
        )

        if (
            prepared
            and
            prepared.filter.decision
            == "pass"
        ):
            results.append(
                prepared.model_dump()
            )

    return {
        "count": len(results),
        "items": results,
    }
