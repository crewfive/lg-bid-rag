from app.schemas import (
    FilterResult,
    Notice,
    RuleHit,
    ScreenFields,
)


# --------------------------------
# 대기업 SW 참여제한
# 최초 공고 자동 제외 여부
# --------------------------------

HARD_EXCLUDE_LARGE_COMPANY_FIRST_SW = True


# --------------------------------
# R4. IT와 무관한 사업 (세부품명 분류)
#
# 2026년 1월 용역 공고 약 2만 건의 세부품명 184개(대분류 포함)를 보고 정했다 (세부품명_목록.csv).
# 아래 대분류는 IT와 무관하므로 에이전트를 돌리기 전에 제외한다.
# 단, IT_ITEM_EXCEPTIONS 품명은 대분류가 여기 있어도 통과시킨다.
# '행사관리 및 기타 사업 지원서비스'는 기타사업지원서비스만 통과 (해양AI·전자지불처럼 LG가 응찰한 사업이 있음).
# 연구조사서비스·ICT 서비스·정보통신방송서비스, 그리고 대분류가 비어 있거나 처음 보는 대분류는 통과시킨다.
# --------------------------------

NON_IT_CATEGORIES = {
    "여행*숙박*음식*운송및보험서비스",
    "폐기물처리및재활용서비스",
    "시설물관리및청소서비스",
    "기술용역",
    "교육및전문직종/기술서비스",
    "임대*위탁및수리서비스",
    "매체제작,디자인,홍보/마케팅서비스",
}
PARTIAL_CATEGORY = "행사관리및기타사업지원서비스"
PARTIAL_CATEGORY_KEEP = {"기타사업지원서비스"}
IT_ITEM_EXCEPTIONS = {"정보통신감리용역", "정보통신설계용역", "정보화교육서비스"}


def _key(value: str | None) -> str:
    """대분류·품명 비교용: 공백 제거 ('행사관리 및 기타 사업 지원서비스 ' 같은 끝 공백 포함)."""
    return "".join((value or "").split())


def not_it_reason(notice: Notice) -> str | None:
    """IT와 무관한 세부품명이면 제외 사유, 아니면 None."""
    category, item = _key(notice.classification_large), _key(notice.classification_name)
    if item in IT_ITEM_EXCEPTIONS:
        return None
    if category in NON_IT_CATEGORIES:
        return f"IT와 무관한 분류 ({notice.classification_large.strip()} > {notice.classification_name})"
    if category == PARTIAL_CATEGORY and item not in PARTIAL_CATEGORY_KEEP:
        return f"IT와 무관한 분류 ({notice.classification_large.strip()} > {notice.classification_name})"
    return None


# --------------------------------
# 1차 필터
# OpenAPI 데이터만으로 판단
# --------------------------------

def apply_pre_filter(
    notice: Notice,
) -> FilterResult:

    hard_exclusions: list[RuleHit] = []
    flags: list[str] = []

    # --------------------------------
    # R0. 취소공고
    # --------------------------------

    if notice.notice_kind == "취소공고":

        hard_exclusions.append(
            RuleHit(
                rule_id="R0_CANCELLED_NOTICE",
                reason="취소된 입찰공고",
                value=notice.notice_kind,
            )
        )

    # --------------------------------
    # R2. 물품 / 공사
    # --------------------------------

    if notice.procurement_category in {
        "물품",
        "공사",
    }:

        hard_exclusions.append(
            RuleHit(
                rule_id="R2_OUT_OF_SCOPE_CATEGORY",
                reason=(
                    "분석 대상은 용역 중심이며 "
                    "물품/공사는 범위 밖"
                ),
                value=notice.procurement_category,
            )
        )

    # --------------------------------
    # R3. 처음부터 수의계약
    #
    # 앞선 경쟁 공고가 없는
    # 최초 수의 공고는 제외
    # --------------------------------

    if (
        notice.notice_type == "수의"
        and not notice.has_previous_competitive
    ):

        hard_exclusions.append(
            RuleHit(
                rule_id=(
                    "R3_DIRECT_CONTRACT_FROM_START"
                ),
                reason=(
                    "앞선 경쟁 공고가 없는 "
                    "처음부터 수의 공고"
                ),
                value="수의",
            )
        )

    # --------------------------------
    # R4. IT와 무관한 사업 (세부품명 분류)
    # --------------------------------

    reason = not_it_reason(notice)
    if reason:

        hard_exclusions.append(
            RuleHit(
                rule_id="R4_NOT_IT_CATEGORY",
                reason=reason,
                value=notice.classification_name,
            )
        )

    # --------------------------------
    # 정보화사업 여부
    #
    # 아니오 / 값 없음 / 확인 불가는
    # 이 단계에서 자동 제외하지 않는다.
    #
    # RFP 또는 Agent가 사업 성격을
    # 추가 확인할 수 있도록 flag만 기록
    # --------------------------------

    if notice.informatization in {
        "아니오",
        "값 없음",
        "확인 불가",
    }:

        flags.append(
            "CHECK_INFORMATIZATION_CONTEXT"
        )

    # --------------------------------
    # 최종 1차 판단
    # --------------------------------

    decision = (
        "excluded"
        if hard_exclusions
        else "pass"
    )

    return FilterResult(
        decision=decision,
        hard_exclusions=hard_exclusions,
        flags=flags,
        needs_human_review=False,
    )


# --------------------------------
# 2차 필터
# 나라장터 상세 화면값까지
# 조회한 뒤 판단
# --------------------------------

def apply_screen_filter(
    notice: Notice,
    screen: ScreenFields,
    pre_result: FilterResult,
) -> FilterResult:

    hard_exclusions = (
        pre_result.hard_exclusions.copy()
    )

    flags = (
        pre_result.flags.copy()
    )

    needs_human_review = (
        pre_result.needs_human_review
    )

    # --------------------------------
    # 이미 1차 필터에서 제외된 경우
    #
    # 추가 화면판단 없이 그대로 반환
    # --------------------------------

    if pre_result.decision == "excluded":
        return pre_result

    # --------------------------------
    # R1. 중기간경쟁제품
    #
    # 화면에서 명확하게 "예"일 때만
    # 자동 제외
    #
    # 칸 없음 / 조회 실패는
    # 절대 "아니오"로 간주하지 않는다.
    # --------------------------------

    if screen.middle_market_product == "예":

        hard_exclusions.append(
            RuleHit(
                rule_id=(
                    "R1_MIDDLE_MARKET_PRODUCT"
                ),
                reason=(
                    "중기간경쟁제품은 "
                    "규칙 기반 제외 대상"
                ),
                value="예",
            )
        )

    # --------------------------------
    # 화면 조회 불완전
    # --------------------------------

    if screen.query_status != "success":

        if (
            "SCREEN_FIELD_UNCERTAIN"
            not in flags
        ):
            flags.append(
                "SCREEN_FIELD_UNCERTAIN"
            )

        needs_human_review = True

    # --------------------------------
    # R4.
    # 대기업 SW사업자 참여제한 예외
    #
    # 주의:
    # large_company_allowed == "아니오"
    # 하나만으로 대기업 참여불가를
    # 판단하면 안 된다.
    #
    # 자동 제외 조건:
    #
    # 1. 대기업 참여제한 예외 = 아니오
    # 2. 정보화사업 = 예
    # 3. 최초 공고
    #
    # 위 세 조건이 모두 충족될 때만
    # 자동 제외한다.
    # --------------------------------

    if (
        screen.large_company_allowed == "아니오"
        and notice.informatization == "예"
    ):

        # --------------------------------
        # 재공고
        #
        # 재공고에서는 재발주에 따른
        # 대기업 참여 예외가 적용될 수 있으므로
        # 자동 제외하지 않는다.
        # --------------------------------

        if notice.is_rebid:

            if (
                "CHECK_REBID_LARGE_COMPANY_EXCEPTION"
                not in flags
            ):
                flags.append(
                    "CHECK_REBID_LARGE_COMPANY_EXCEPTION"
                )

            needs_human_review = True

        # --------------------------------
        # 최초 공고
        # --------------------------------

        else:

            if (
                HARD_EXCLUDE_LARGE_COMPANY_FIRST_SW
            ):

                hard_exclusions.append(
                    RuleHit(
                        rule_id=(
                            "R4_LARGE_COMPANY_FIRST_SW"
                        ),
                        reason=(
                            "대기업 SW사업자 참여제한 "
                            "예외 미적용(아니오) "
                            "+ 정보화사업(예) "
                            "+ 최초 공고이므로 자동 제외"
                        ),
                        value="아니오",
                    )
                )

            else:

                if (
                    "CHECK_LARGE_COMPANY_RESTRICTION"
                    not in flags
                ):
                    flags.append(
                        "CHECK_LARGE_COMPANY_RESTRICTION"
                    )

                needs_human_review = True

    # --------------------------------
    # 대기업 화면값은 아니오인데
    # 정보화사업 여부가 불명확한 경우
    #
    # 자동 제외하지 않고
    # 문서 / Agent 검토 대상으로 유지
    # --------------------------------

    elif (
        screen.large_company_allowed == "아니오"
        and notice.informatization
        in {
            "값 없음",
            "확인 불가",
        }
    ):

        if (
            "CHECK_LARGE_COMPANY_RESTRICTION"
            not in flags
        ):
            flags.append(
                "CHECK_LARGE_COMPANY_RESTRICTION"
            )

        needs_human_review = True

    # --------------------------------
    # 최종 판단
    # --------------------------------

    decision = (
        "excluded"
        if hard_exclusions
        else "pass"
    )

    return FilterResult(
        decision=decision,
        hard_exclusions=hard_exclusions,
        flags=flags,
        needs_human_review=needs_human_review,
    )
    