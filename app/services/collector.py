import os
import requests
from dotenv import load_dotenv

from app.schemas import Notice


load_dotenv()

G2B_API_KEY = os.getenv("G2B_API_KEY")

BASE_URL = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService"


def _extra_files(item: dict) -> dict:
    """나라장터 첨부 4~10 (ntceSpecFileNm4~10, ntceSpecDocUrl4~10). 1~3은 아래에서 따로 읽는다 (2026-11-29)."""
    out = {}
    for i in range(4, 11):
        out[f"file_{i}_name"] = item.get(f"ntceSpecFileNm{i}") or None
        out[f"file_{i}_url"] = item.get(f"ntceSpecDocUrl{i}") or None
    return out


# -----------------------------
# 1. 기존 Mock 데이터
# -----------------------------

MOCK_NOTICES = [
    Notice(
        bid_no="TEST-001",
        title="AI 데이터 플랫폼 구축",
        agency="테스트기관 A",
        amount=1_500_000_000,
        procurement_category="용역",
        notice_type="경쟁",
        is_rebid=False,
        informatization="예",
        is_sw_business=True,
    ),
    Notice(
        bid_no="TEST-002",
        title="정보시스템 구축",
        agency="테스트기관 B",
        amount=980_000_000,
        procurement_category="용역",
        notice_type="경쟁",
        is_rebid=True,
        has_previous_competitive=True,
        informatization="예",
        is_sw_business=True,
    ),
    Notice(
        bid_no="TEST-003",
        title="전산 장비 구매",
        agency="테스트기관 C",
        amount=300_000_000,
        procurement_category="물품",
        notice_type="경쟁",
        is_rebid=False,
        informatization="아니오",
        is_sw_business=False,
    ),
]


def collect_mock_notices() -> list[Notice]:
    """실제 OpenAPI 연결 전 서버 흐름 테스트용."""
    return MOCK_NOTICES.copy()


def get_mock_notice(bid_no: str) -> Notice | None:
    for notice in MOCK_NOTICES:
        if notice.bid_no == bid_no:
            return notice

    return None


# -----------------------------
# 2. 실제 나라장터 데이터 변환 함수
# -----------------------------

def normalize_informatization(value: str | None) -> str:
    """
    나라장터 infoBizYn 값을
    우리 프로젝트에서 사용하는 값으로 변환한다.
    """

    if not value:
        return "값 없음"

    value = value.strip().upper()

    if value in ("Y", "예"):
        return "예"

    if value in ("N", "아니오"):
        return "아니오"

    return "확인 불가"


# -----------------------------
# 3. 실제 나라장터 OpenAPI
# -----------------------------

def collect_real_notices(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
):
    """
    나라장터 용역 입찰공고를 등록일시 기준으로 조회한다.

    begin_dt/end_dt 형식:
    YYYYMMDDHHMM

    예:
    202610010000
    """

    if not G2B_API_KEY:
        raise RuntimeError(
            "G2B_API_KEY가 .env에 설정되어 있지 않습니다."
        )

    url = f"{BASE_URL}/getBidPblancListInfoServc"

    params = {
        "ServiceKey": G2B_API_KEY,
        "numOfRows": num_of_rows,
        "pageNo": page_no,
        "type": "json",
        "inqryDiv": "1",
        "inqryBgnDt": begin_dt,
        "inqryEndDt": end_dt,
    }

    response = requests.get(
        url,
        params=params,
        timeout=20,
    )

    response.raise_for_status()

    return response.json()


# -----------------------------
# 4. 필요한 데이터 추출
# -----------------------------

def extract_notice_items(data: dict) -> list[dict]:
    items = (
        data.get("response", {})
        .get("body", {})
        .get("items", [])
    )

    results = []

    for item in items:
        results.append({
            "bid_no": item.get("bidNtceNo"),
            "bid_order": item.get("bidNtceOrd"),

            "title": item.get("bidNtceNm"),

            "notice_agency": item.get("ntceInsttNm"),
            "agency": item.get("dminsttNm"),

            "notice_date": item.get("bidNtceDt"),
            "deadline": item.get("bidClseDt"),

            "bid_method": item.get("bidMethdNm"),
            "contract_method": item.get(
                "cntrctCnclsMthdNm"
            ),

            "is_rebid": (
                item.get("reNtceYn") == "Y"
            ),

            "notice_kind": item.get(
                "ntceKindNm"
            ),

            "previous_bid_no": (
                item.get("befBidBbancNo")
                or None
            ),

            "budget_amount": (
                int(item["asignBdgtAmt"])
                if item.get("asignBdgtAmt")
                else None
            ),

            "estimated_price": (
                int(item["presmptPrce"])
                if item.get("presmptPrce")
                else None
            ),

            # 수정된 부분
            "informatization":
                normalize_informatization(
                    item.get("infoBizYn")
                ),

            "detail_url": item.get(
                "bidNtceDtlUrl"
            ),

            "classification_large": item.get(
                "pubPrcrmntLrgClsfcNm"
            ),

            "classification_middle": item.get(
                "pubPrcrmntMidClsfcNm"
            ),

            "classification_name": item.get(
                "pubPrcrmntClsfcNm"
            ),

            "tech_eval_rate": (
                item.get("techAbltEvlRt")
                or None
            ),

            "price_eval_rate": (
                item.get("bidPrceEvlRt")
                or None
            ),

            "file_1_name": (
                item.get("ntceSpecFileNm1")
                or None
            ),

            "file_1_url": (
                item.get("ntceSpecDocUrl1")
                or None
            ),

            "file_2_name": (
                item.get("ntceSpecFileNm2")
                or None
            ),

            "file_2_url": (
                item.get("ntceSpecDocUrl2")
                or None
            ),

            "file_3_name": (
                item.get("ntceSpecFileNm3")
                or None
            ),

            "file_3_url": (
                item.get("ntceSpecDocUrl3")
                or None
            ),

            **_extra_files(item),
        })

    return results

def normalize_notice_type(contract_method: str | None) -> str:
    """
    나라장터 계약방법을 프로젝트의 단순 분류로 변환한다.
    """

    if not contract_method:
        return "기타"

    if "수의" in contract_method:
        return "수의"

    if "경쟁" in contract_method:
        return "경쟁"

    return "기타"

def convert_to_notice(item: dict) -> Notice:
    """
    나라장터 OpenAPI 원본 공고 1건을
    프로젝트의 Notice 객체로 변환한다.
    """

    contract_method = item.get("cntrctCnclsMthdNm")

    amount = None

    if item.get("presmptPrce"):
        try:
            amount = int(item["presmptPrce"])
        except (ValueError, TypeError):
            amount = None

    vat = None

    if item.get("VAT"):
        try:
            vat = int(item["VAT"])
        except (ValueError, TypeError):
            vat = None

    return Notice(
        bid_no=item.get("bidNtceNo", ""),
        title=item.get("bidNtceNm", ""),
        agency=item.get("dminsttNm", ""),

        amount=amount,
        vat=vat,

        procurement_category="용역",

        notice_type=normalize_notice_type(
            contract_method
        ),

        is_rebid=item.get("reNtceYn") == "Y",

        # 이전 공고가 있다고 해서
        # 이전 공고가 경쟁공고라고 확정할 수는 없음
        has_previous_competitive=False,

        informatization=normalize_informatization(
            item.get("infoBizYn")
        ),

        # 현재 API 값만으로 SW 사업 여부는 확정하지 않음
        is_sw_business=None,

        bid_order=item.get("bidNtceOrd"),
        notice_kind=item.get("ntceKindNm"),

        previous_bid_no=(
            item.get("befBidBbancNo")
            or None
        ),

        notice_agency=item.get("ntceInsttNm"),
        notice_date=item.get("bidNtceDt"),
        deadline=item.get("bidClseDt"),

        bid_method=item.get("bidMethdNm"),
        contract_method=contract_method,

        detail_url=item.get("bidNtceDtlUrl"),

        classification_large=item.get(
            "pubPrcrmntLrgClsfcNm"
        ),

        classification_middle=item.get(
            "pubPrcrmntMidClsfcNm"
        ),

        classification_name=item.get(
            "pubPrcrmntClsfcNm"
        ),

        tech_eval_rate=(
            item.get("techAbltEvlRt")
            or None
        ),

        price_eval_rate=(
            item.get("bidPrceEvlRt")
            or None
        ),

        file_1_name=(
            item.get("ntceSpecFileNm1")
            or None
        ),

        file_1_url=(
            item.get("ntceSpecDocUrl1")
            or None
        ),

        file_2_name=(
            item.get("ntceSpecFileNm2")
            or None
        ),

        file_2_url=(
            item.get("ntceSpecDocUrl2")
            or None
        ),

        file_3_name=(
            item.get("ntceSpecFileNm3")
            or None
        ),

        file_3_url=(
            item.get("ntceSpecDocUrl3")
            or None
        ),

        **_extra_files(item),
    )

def collect_real_notice_models(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
) -> list[Notice]:

    data = collect_real_notices(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    items = (
        data.get("response", {})
        .get("body", {})
        .get("items", [])
    )

    notices = []

    for item in items:
        notices.append(
            convert_to_notice(item)
        )

    return notices

def collect_real_notice_by_bid_no(
    bid_no: str,
) -> Notice | None:
    """
    공고번호로 나라장터 용역 공고 1건을 조회한다.

    같은 공고번호에 여러 차수가 존재하면
    가장 높은 차수를 반환한다.
    """

    if not G2B_API_KEY:
        raise RuntimeError(
            "G2B_API_KEY가 .env에 설정되어 있지 않습니다."
        )

    url = f"{BASE_URL}/getBidPblancListInfoServc"

    params = {
        "ServiceKey": G2B_API_KEY,
        "pageNo": 1,
        "numOfRows": 100,
        "type": "json",

        # 공고번호 기준 조회
        "inqryDiv": "2",
        "bidNtceNo": bid_no.strip(),
    }

    response = requests.get(
        url,
        params=params,
        timeout=20,
    )

    response.raise_for_status()

    data = response.json()

    # 중요:
    # 여기서는 extract_notice_items()를 사용하지 않는다.
    # convert_to_notice()가 나라장터 원본 필드명을 사용하기 때문.
    items = (
        data.get("response", {})
        .get("body", {})
        .get("items", [])
    )

    if not items:
        return None

    # 혹시 단일 dict 형태로 오는 경우에도 대응
    if isinstance(items, dict):
        items = [items]

    # 요청한 공고번호와 정확하게 일치하는 것만 선택
    matched_items = [
        item
        for item in items
        if str(
            item.get("bidNtceNo", "")
        ).strip() == bid_no.strip()
    ]

    if not matched_items:
        return None

    # 원본 API 데이터를 Notice 객체로 변환
    notices = [
        convert_to_notice(item)
        for item in matched_items
    ]

    # 같은 공고번호의 여러 차수가 존재할 수 있으므로
    # 가장 높은 차수를 선택
    def order_number(notice: Notice) -> int:
        try:
            return int(
                notice.bid_order or "0"
            )
        except (ValueError, TypeError):
            return 0

    notices.sort(
        key=order_number,
        reverse=True,
    )

    return notices[0]