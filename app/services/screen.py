import time
import requests

from app.schemas import ScreenFields


# --------------------------------
# 1. 기존 Mock 화면값
# --------------------------------

MOCK_SCREEN = {
    "TEST-001": ScreenFields(
        large_company_allowed="아니오",
        middle_market_product="아니오",
        query_status="success",
    ),
    "TEST-002": ScreenFields(
        large_company_allowed="아니오",
        middle_market_product="아니오",
        exception_reason="재공고 예외 여부 문서 확인 필요",
        query_status="success",
    ),
    "TEST-003": ScreenFields(
        large_company_allowed="칸 없음",
        middle_market_product="아니오",
        query_status="field_missing",
    ),
}


def get_mock_screen_fields(bid_no: str) -> ScreenFields:
    """실제 화면 조회 연결 전 테스트용."""
    return MOCK_SCREEN.get(
        bid_no,
        ScreenFields(query_status="request_failed"),
    )


# --------------------------------
# 2. 실제 나라장터 화면 조회
# --------------------------------

SCREEN_URL = (
    "https://www.g2b.go.kr/"
    "pn/pnp/pnpe/ItemBidPbac/"
    "selectItemAnncMngV.do"
)

WAIT = 1.5


def get_real_screen_fields(
    bid_no: str,
    bid_ord: str = "000",
) -> ScreenFields:
    """
    나라장터 상세 화면 내부 데이터를 조회하여
    대기업 참여 가능 표시와 중기간경쟁제품 여부를 가져온다.
    """

    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "Referer": "https://www.g2b.go.kr/",
    }

    # 같은 공고번호라도 차수가 000/001/002일 수 있으므로 순차 확인
    orders = []

    for ord_ in (bid_ord, "000", "001", "002"):
        if ord_ not in orders:
            orders.append(ord_)

    for ord_ in orders:

        payload = {
            "dmItemMap": {
                "bidPbancNo": bid_no,
                "bidPbancOrd": ord_,
            }
        }

        try:
            response = requests.post(
                SCREEN_URL,
                headers=headers,
                json=payload,
                timeout=15,
            )

            response.raise_for_status()

            data = response.json() or {}

            item = data.get("dmItemMap") or {}

            # 해당 차수의 공고가 실제로 조회된 경우
            if item.get("bidPbancNm"):

                large_company_raw = (
                    item.get("lrcoPtcpLmtExcpYnNm")
                )

                exception_reason = (
                    item.get("lrcoPtcpLmtExcpRsnNm")
                    or None
                )

                middle_market_raw = (
                    item.get("smrlCmptItemYn")
                )

                # ------------------------
                # 대기업 참여 가능 표시
                # ------------------------

                if large_company_raw in ("예", "아니오"):
                    large_company = large_company_raw
                else:
                    large_company = "칸 없음"

                # ------------------------
                # 중기간경쟁제품
                # ------------------------

                if middle_market_raw == "Y":
                    middle_market = "예"

                elif middle_market_raw == "N":
                    middle_market = "아니오"

                else:
                    middle_market = "칸 없음"

                # 하나라도 화면 칸 자체가 없으면
                # 자동 확정하지 않고 field_missing
                if (
                    large_company == "칸 없음"
                    or middle_market == "칸 없음"
                ):
                    query_status = "field_missing"

                else:
                    query_status = "success"

                return ScreenFields(
                    large_company_allowed=large_company,
                    middle_market_product=middle_market,
                    exception_reason=exception_reason,
                    query_status=query_status,
                )

        except (
            requests.RequestException,
            ValueError,
        ):
            pass

        time.sleep(WAIT)

    # 000/001/002 모두 실패한 경우
    return ScreenFields(
        large_company_allowed="확인 불가",
        middle_market_product="확인 불가",
        exception_reason=None,
        query_status="request_failed",
    )
    
def self_check():
    """
    나라장터 내부 화면 조회가 정상 동작하는지 확인한다.
    """

    test_cases = {
        "R26BK01454082": "아니오",
        "R26BK01357934": "예",
        "R26BK01547046": "칸 없음",
    }

    print("\n===== 나라장터 화면 조회 Self Check =====")

    for bid_no, expected in test_cases.items():

        screen = get_real_screen_fields(bid_no)

        actual = screen.large_company_allowed

        if actual == expected:
            result = "OK"
        else:
            result = "확인 필요"

        print("------------------------------")
        print("공고번호:", bid_no)
        print("기대값:", expected)
        print("실제값:", actual)
        print("조회상태:", screen.query_status)
        print("결과:", result)