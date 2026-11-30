from app.schemas import Notice
from app.services.collector import (
    collect_real_notice_by_bid_no,
)


# --------------------------------
# 이전 공고 1단계 조회
# --------------------------------

def trace_previous_notice(
    notice: Notice,
) -> dict:
    """
    현재 공고의 이전 공고번호가 존재할 경우
    이전 공고를 실제 나라장터에서 조회한다.
    """

    if not notice.previous_bid_no:

        return {
            "checked": False,
            "reason": "이전 공고번호 없음",

            "previous_bid_no": None,

            "previous_notice_found": False,

            "previous_notice_type": None,
            "previous_contract_method": None,
            "previous_title": None,

            "was_competitive": False,
        }

    try:
        previous = collect_real_notice_by_bid_no(
            notice.previous_bid_no
        )

    except Exception as e:

        return {
            "checked": True,
            "reason": (
                "이전 공고 조회 중 오류 발생"
            ),

            "previous_bid_no":
                notice.previous_bid_no,

            "previous_notice_found": False,

            "previous_notice_type": None,
            "previous_contract_method": None,
            "previous_title": None,

            "was_competitive": False,

            "error": str(e),
        }

    if previous is None:

        return {
            "checked": True,
            "reason":
                "이전 공고 조회 실패 또는 없음",

            "previous_bid_no":
                notice.previous_bid_no,

            "previous_notice_found": False,

            "previous_notice_type": None,
            "previous_contract_method": None,
            "previous_title": None,

            "was_competitive": False,
        }

    was_competitive = (
        previous.notice_type == "경쟁"
    )

    return {
        "checked": True,
        "reason": "이전 공고 조회 완료",

        "previous_bid_no":
            notice.previous_bid_no,

        "previous_notice_found": True,

        "previous_notice_type":
            previous.notice_type,

        "previous_contract_method":
            previous.contract_method,

        "previous_title":
            previous.title,

        "was_competitive":
            was_competitive,
    }


# --------------------------------
# 이전 경쟁공고 여부 갱신
# --------------------------------

def enrich_previous_competitive(
    notice: Notice,
) -> Notice:
    """
    이전 공고를 확인하여
    has_previous_competitive 값을 갱신한다.
    """

    # 이전 공고번호가 없으면 그대로
    if not notice.previous_bid_no:
        return notice

    trace = trace_previous_notice(
        notice
    )

    return notice.model_copy(
        update={
            "has_previous_competitive":
                trace["was_competitive"]
        }
    )


# --------------------------------
# 같은 사업 공고 체인 추적
# --------------------------------

def trace_business_chain(
    notice: Notice,
    max_depth: int = 10,
) -> dict:
    """
    현재 공고에서 previous_bid_no를 계속 따라가
    같은 사업의 최초 공고까지 추적한다.

    business_id:
        확인 가능한 가장 오래된 공고번호

    resolved:
        최초 공고까지 정상적으로 추적했는지 여부

    예:
        C -> B -> A

        business_id = A
        chain = [C, B, A]
    """

    chain = [
        notice.bid_no
    ]

    visited = {
        notice.bid_no
    }

    current_notice = notice

    # 현재 공고 자체를 기본 business_id로 둔다.
    business_id = notice.bid_no

    for depth in range(max_depth):

        previous_bid_no = (
            current_notice.previous_bid_no
        )

        # --------------------------------
        # 더 이전 공고가 없음
        # → 현재 위치가 최초 공고
        # --------------------------------

        if not previous_bid_no:

            return {
                "business_id":
                    business_id,

                "resolved": True,

                "reason":
                    "최초 공고까지 추적 완료",

                "root_bid_no":
                    business_id,

                "chain":
                    chain,

                "depth":
                    len(chain) - 1,
            }

        # --------------------------------
        # 순환 참조 방지
        # --------------------------------

        if previous_bid_no in visited:

            return {
                "business_id":
                    business_id,

                "resolved": False,

                "reason":
                    "이전 공고 관계에서 순환 참조가 발견됨",

                "root_bid_no":
                    None,

                "chain":
                    chain,

                "depth":
                    len(chain) - 1,

                "loop_bid_no":
                    previous_bid_no,
            }

        # --------------------------------
        # 연결되어 있다는 사실은 알고 있으므로
        # 우선 business_id 후보를 이전 공고로 이동
        # --------------------------------

        business_id = previous_bid_no

        chain.append(
            previous_bid_no
        )

        visited.add(
            previous_bid_no
        )

        # --------------------------------
        # 실제 이전 공고 조회
        # --------------------------------

        try:

            previous_notice = (
                collect_real_notice_by_bid_no(
                    previous_bid_no
                )
            )

        except Exception as e:

            return {
                "business_id":
                    business_id,

                "resolved": False,

                "reason":
                    "이전 공고 조회 중 오류가 발생하여 "
                    "최초 공고까지 확인하지 못함",

                "root_bid_no":
                    None,

                "chain":
                    chain,

                "depth":
                    len(chain) - 1,

                "error":
                    str(e),
            }

        # --------------------------------
        # 이전 공고번호는 있는데
        # 실제 조회가 안 되는 경우
        # --------------------------------

        if previous_notice is None:

            return {
                "business_id":
                    business_id,

                "resolved": False,

                "reason":
                    "이전 공고번호는 확인했으나 "
                    "해당 공고를 조회하지 못함",

                "root_bid_no":
                    None,

                "chain":
                    chain,

                "depth":
                    len(chain) - 1,
            }

        # 이전 공고를 기준으로 다시 반복
        current_notice = previous_notice

    # --------------------------------
    # max_depth 초과
    # --------------------------------

    return {
        "business_id":
            business_id,

        "resolved": False,

        "reason":
            "최대 이전 공고 추적 횟수를 초과함",

        "root_bid_no":
            None,

        "chain":
            chain,

        "depth":
            len(chain) - 1,
    }


# --------------------------------
# business_id만 간단히 가져오기
# --------------------------------

def get_business_id(
    notice: Notice,
) -> str:
    """
    현재 공고가 속한 사업의 business_id를 반환한다.

    정상 추적:
        최초 공고번호 반환

    추적 중 일부 조회 실패:
        확인 가능한 가장 오래된 공고번호 반환
    """

    result = trace_business_chain(
        notice
    )

    return result["business_id"]