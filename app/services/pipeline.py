from app.schemas import (
    Notice,
    PreparedNotice,
    ScreenFields,
)

from app.services.collector import get_mock_notice

from app.services.rules import (
    apply_pre_filter,
    apply_screen_filter,
)

from app.services.screen import (
    get_mock_screen_fields,
    get_real_screen_fields,
)

from app.services.history import (
    enrich_previous_competitive,
)


# --------------------------------
# 1. 기존 Mock 파이프라인
# --------------------------------

def prepare_notice(
    bid_no: str,
) -> PreparedNotice | None:
    """
    기존 FastAPI Mock 테스트용.

    공고번호를 받아서
    Mock Notice → 1차 필터 → Mock 화면값
    → 2차 필터까지 처리한다.
    """

    notice = get_mock_notice(bid_no)

    if notice is None:
        return None

    # -----------------------------
    # 1차 필터
    # -----------------------------

    pre_result = apply_pre_filter(notice)

    # 1차에서 이미 제외된 경우
    if pre_result.decision == "excluded":

        screen = ScreenFields(
            large_company_allowed="확인 불가",
            middle_market_product="확인 불가",
            exception_reason=None,
            query_status="skipped",
        )

        return PreparedNotice(
            notice=notice,
            screen=screen,
            filter=pre_result,
            agent_required=False,
        )

    # -----------------------------
    # Mock 화면값 조회
    # -----------------------------

    screen = get_mock_screen_fields(
        notice.bid_no
    )

    # -----------------------------
    # 2차 필터
    # -----------------------------

    final_result = apply_screen_filter(
        notice,
        screen,
        pre_result,
    )

    return PreparedNotice(
        notice=notice,
        screen=screen,
        filter=final_result,

        agent_required=(
            final_result.decision == "pass"
        ),
    )


# --------------------------------
# 2. 실제 나라장터 파이프라인
# --------------------------------

def prepare_real_notice(
    notice: Notice,
) -> PreparedNotice:
    """
    실제 나라장터 공고 1건을 처리한다.

    순서:
    1. OpenAPI 기반 1차 필터
    2. 1차 탈락 시 화면조회 생략
    3. 통과 시 실제 나라장터 화면조회
    4. 화면값 기반 2차 필터
    5. PreparedNotice 반환
    """
    
     # 이전 공고가 있으면 먼저 실제 조회
    notice = enrich_previous_competitive(
        notice
    )

    # -----------------------------
    # 1차 필터
    # -----------------------------

    pre_result = apply_pre_filter(notice)

    # -----------------------------
    # 1차에서 제외
    # -----------------------------

    if pre_result.decision == "excluded":

        screen = ScreenFields(
            large_company_allowed="확인 불가",
            middle_market_product="확인 불가",
            exception_reason=None,
            query_status="skipped",
        )

        return PreparedNotice(
            notice=notice,
            screen=screen,
            filter=pre_result,
            agent_required=False,
        )

    # -----------------------------
    # 실제 나라장터 화면조회
    # -----------------------------

    screen = get_real_screen_fields(
        notice.bid_no,
        notice.bid_order or "000",
    )

    # -----------------------------
    # 2차 필터
    # -----------------------------

    final_result = apply_screen_filter(
        notice,
        screen,
        pre_result,
    )

    # -----------------------------
    # 최종 결과
    # -----------------------------

    return PreparedNotice(
        notice=notice,
        screen=screen,
        filter=final_result,

        # 하드 제외되지 않은 공고는
        # 다음 Agent 분석 대상으로 전달
        agent_required=(
            final_result.decision == "pass"
        ),
    )