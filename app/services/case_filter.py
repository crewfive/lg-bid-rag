from datetime import datetime

from app.schemas import Notice
from app.services.collector import (
    collect_real_notice_by_bid_no,
)
from app.services.history import (
    trace_business_chain,
)


# =========================================================
# 날짜 변환
# =========================================================

def _parse_datetime(
    value: str | None,
) -> datetime | None:
    """
    나라장터 공고일 문자열을 datetime으로 변환한다.

    지원 예:
        2026-10-01 08:36:49
        2026-10-01
        202610010836
        20261001
    """

    if not value:
        return None

    value = str(value).strip()

    formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%Y%m%d%H%M",
        "%Y%m%d",
    ]

    for fmt in formats:

        try:

            return datetime.strptime(
                value,
                fmt,
            )

        except ValueError:
            continue

    return None


# =========================================================
# 과거 사례 business_id 확인
# =========================================================

def _resolve_case_business(
    case: dict,
) -> dict:
    """
    과거 사례의 business_id를 확인한다.

    1. case에 business_id가 이미 있으면 우선 사용
    2. repository에서 business_resolved=False이면
       완전히 확인되지 않은 사업으로 처리
    3. business_id가 없으면 bid_no로 나라장터 조회
    4. previous_bid_no를 따라 business chain 추적
    """

    # --------------------------------
    # repository에서 이미 계산한
    # business_id가 있는 경우
    # --------------------------------

    existing_business_id = (
        case.get(
            "business_id"
        )
    )

    if existing_business_id:

        # repository가 명시적으로
        # 사업 연결 미확인 상태라고 표시한 경우
        if (
            case.get(
                "business_resolved"
            )
            is False
        ):

            return {
                "business_id":
                    existing_business_id,

                "resolved":
                    False,

                "source":
                    case.get(
                        "business_id_source",
                        "dataset",
                    ),

                "reason":
                    "business_id는 있으나 "
                    "사업 연결관계가 완전히 확인되지 않았습니다.",
            }

        # business_id가 있고
        # unresolved 상태가 아니면 사용
        return {
            "business_id":
                existing_business_id,

            "resolved":
                True,

            "source":
                case.get(
                    "business_id_source",
                    "dataset",
                ),
        }

    # --------------------------------
    # business_id가 없다면
    # bid_no 필요
    # --------------------------------

    bid_no = case.get(
        "bid_no"
    )

    if not bid_no:

        return {
            "business_id":
                None,

            "resolved":
                False,

            "source":
                None,

            "reason":
                "과거 사례에 bid_no가 없습니다.",
        }

    # --------------------------------
    # 실제 나라장터 공고 조회
    # --------------------------------

    try:

        notice = (
            collect_real_notice_by_bid_no(
                bid_no
            )
        )

    except Exception as e:

        return {
            "business_id":
                None,

            "resolved":
                False,

            "source":
                "g2b_lookup",

            "reason":
                "과거 사례 공고 조회 중 오류 발생",

            "error":
                str(e),
        }

    if notice is None:

        return {
            "business_id":
                None,

            "resolved":
                False,

            "source":
                "g2b_lookup",

            "reason":
                "과거 사례 공고를 찾지 못했습니다.",
        }

    # --------------------------------
    # 동일 사업 체인 추적
    # --------------------------------

    try:

        result = (
            trace_business_chain(
                notice
            )
        )

    except Exception as e:

        return {
            "business_id":
                None,

            "resolved":
                False,

            "source":
                "business_chain",

            "reason":
                "사업 연결관계 추적 중 오류 발생",

            "error":
                str(e),
        }

    return {
        "business_id":
            result.get(
                "business_id"
            ),

        "resolved":
            result.get(
                "resolved",
                False,
            ),

        "source":
            "business_chain",

        "chain":
            result.get(
                "chain",
                [],
            ),

        "reason":
            result.get(
                "reason"
            ),
    }


# =========================================================
# 참고 사례 누수 방지
# =========================================================

def filter_reference_cases(
    current_notice: Notice,
    cases: list[dict],
    mode: str = "backtest",
) -> dict:
    """
    현재 평가 대상 공고를 기준으로
    과거 참고사례의 데이터 누수를 방지한다.

    사용 가능한 사례 조건:

        case.business_id
            != current.business_id

    AND

        case.case_date
            < current.notice_date

    제외 조건:

        1. CASE_DATE_UNRESOLVED
           사례 날짜를 알 수 없음

        2. FUTURE_OR_CURRENT_DATA
           현재 평가 공고와 같거나 이후 시점의 자료

        3. BUSINESS_ID_UNRESOLVED
           동일 사업 여부를 안전하게 판단할 수 없음

        4. SAME_BUSINESS
           현재 평가 대상과 같은 사업
    """
    
        # --------------------------------
    # 실행 모드 확인
    # --------------------------------

    allowed_modes = {
        "backtest",
        "operational",
    }

    if mode not in allowed_modes:
        raise ValueError(
            "mode는 'backtest' 또는 "
            "'operational'이어야 합니다."
        )

    # =====================================================
    # 현재 평가 공고 business_id
    # =====================================================

    current_business = (
        trace_business_chain(
            current_notice
        )
    )

    current_business_id = (
        current_business.get(
            "business_id"
        )
    )

    # 현재 공고 자체의 사업 연결을
    # 제대로 확인하지 못했다면
    # 누수 방지를 안전하게 수행할 수 없음
    if (
        not current_business_id
        or not current_business.get(
            "resolved",
            False,
        )
    ):

        raise ValueError(
            "현재 평가 공고의 business_id를 "
            "안전하게 확인할 수 없습니다."
        )

    # =====================================================
    # 현재 평가 공고 게시일
    # =====================================================

    current_date = (
        _parse_datetime(
            current_notice.notice_date
        )
    )

    if current_date is None:

        raise ValueError(
            "현재 평가 공고의 notice_date를 "
            "확인할 수 없습니다."
        )

    usable_cases = []
    excluded_cases = []

    # =====================================================
    # 과거 사례 순회
    # =====================================================

    for original_case in cases:

        case = (
            original_case.copy()
        )

        # --------------------------------
        # case_date 우선
        #
        # 자격 사례:
        #   실제 공고일
        #
        # 적합도 사례:
        #   outcome_date
        #
        # 없으면 notice_date 사용
        # --------------------------------

        case_date_value = (
            case.get(
                "case_date"
            )
            or case.get(
                "notice_date"
            )
        )

        case_date = (
            _parse_datetime(
                case_date_value
            )
        )

        # --------------------------------
        # 1. 날짜 확인 불가
        # --------------------------------

        if case_date is None:

            excluded_cases.append(
                {
                    **case,

                    "exclude_reason":
                        "CASE_DATE_UNRESOLVED",

                    "exclude_detail":
                        "사례의 기준 날짜를 확인할 수 없어 "
                        "시점 누수 방지를 위해 제외",
                }
            )

            continue

        # --------------------------------
        # 2. 현재 시점과 같거나
        #    이후의 자료
        # --------------------------------

        if case_date >= current_date:

            excluded_cases.append(
                {
                    **case,

                    "exclude_reason":
                        "FUTURE_OR_CURRENT_DATA",

                    "exclude_detail":
                        "평가 대상 공고 게시시점과 "
                        "같거나 이후의 사례이므로 제외",
                }
            )

            continue

        # --------------------------------
        # 3. 과거 사례 business_id 확인
        # --------------------------------

        business_result = (
            _resolve_case_business(
                case
            )
        )

        case_business_id = (
            business_result.get(
                "business_id"
            )
        )

        if (
            not business_result.get(
                "resolved",
                False,
            )
            or not case_business_id
        ):

            excluded_cases.append(
                {
                    **case,

                    "exclude_reason":
                        "BUSINESS_ID_UNRESOLVED",

                    "exclude_detail":
                        "사례의 사업 연결관계를 "
                        "안전하게 확인하지 못해 제외",

                    "business_check":
                        business_result,
                }
            )

            continue

               # --------------------------------
        # 4. 현재 평가 대상과 같은 사업
        # --------------------------------

        if (
            case_business_id
            == current_business_id
        ):

            # ================================
            # 백테스트
            #
            # 평가 대상과 같은 사업의
            # 모든 공고·사례를 제거한다.
            # ================================

            if mode == "backtest":

                excluded_cases.append(
                    {
                        **case,

                        "business_id":
                            case_business_id,

                        "exclude_reason":
                            "SAME_BUSINESS",

                        "exclude_detail":
                            "백테스트에서는 평가 대상과 "
                            "동일한 사업의 모든 사례를 제외",
                    }
                )

                continue

            # ================================
            # 실제 운영
            #
            # 같은 사업의 이전 공고는
            # 참고자료로 사용할 수 있다.
            #
            # 단, 이전 차수의 자격판정을
            # 현재 차수의 자격 근거로
            # 그대로 사용할 수 없다.
            # ================================

            if mode == "operational":

                case[
                    "same_business_reference"
                ] = True

                case[
                    "usage_restriction"
                ] = (
                    "reference_only_"
                    "not_current_eligibility_evidence"
                )

        # --------------------------------
        # 모든 조건 통과
        # → Agent가 사용할 수 있는 과거 사례
        # --------------------------------

        usable_cases.append(
            {
                **case,

                "business_id":
                    case_business_id,

                "case_date":
                    case_date_value,
            }
        )

        # =====================================================
    # 결과
    # =====================================================

    return {
        "mode":
            mode,

        "current_bid_no":
            current_notice.bid_no,

        "current_business_id":
            current_business_id,

        "current_business_resolved":
            current_business.get(
                "resolved",
                False,
            ),

        "current_notice_date":
            current_notice.notice_date,

        "input_case_count":
            len(
                cases
            ),

        "usable_case_count":
            len(
                usable_cases
            ),

        "excluded_case_count":
            len(
                excluded_cases
            ),

        "usable_cases":
            usable_cases,

        "excluded_cases":
            excluded_cases,
    }