import os
import re
import requests

from dotenv import load_dotenv

from app.services.company_industry import (
    get_valid_company_industries,
)


load_dotenv()


G2B_API_KEY = os.getenv(
    "G2B_API_KEY"
)

BASE_URL = (
    "https://apis.data.go.kr/"
    "1230000/ad/BidPublicInfoService"
)


# --------------------------------
# 1. 나라장터 공고 등록업종/면허 제한 조회
# --------------------------------

def get_bid_license_limits(
    bid_no: str,
    bid_order: str = "000",
) -> list[dict]:

    if not G2B_API_KEY:
        raise RuntimeError(
            "G2B_API_KEY가 설정되어 있지 않습니다."
        )

    url = (
        f"{BASE_URL}/"
        "getBidPblancListInfoLicenseLimit"
    )

    params = {
        "ServiceKey": G2B_API_KEY,
        "pageNo": 1,
        "numOfRows": 100,
        "type": "json",
        "inqryDiv": "2",
        "bidNtceNo": bid_no,
        "bidNtceOrd": bid_order,
    }

    response = requests.get(
        url,
        params=params,
        timeout=20,
    )

    response.raise_for_status()

    data = response.json()

    items = (
        data.get("response", {})
        .get("body", {})
        .get("items", [])
    )

    if not items:
        return []

    if isinstance(items, dict):
        items = [items]

    return items


# --------------------------------
# 2. "업종명/1468" 형식에서
#    업종명과 업종코드 분리
# --------------------------------

def _extract_industry_code(
    value: str | None,
) -> dict | None:

    if not value:
        return None

    value = str(value).strip()

    # 마지막 / 뒤의 숫자를 업종코드로 사용
    match = re.search(
        r"(.+?)/(\d+)\s*$",
        value,
    )

    if not match:
        return None

    return {
        "name": match.group(1).strip(),
        "code": match.group(2).strip(),
    }


# --------------------------------
# 3. 허용업종목록 추출
#
# 예:
# [정보통신공사업/0036]
# [소프트웨어사업자/1468]
# --------------------------------

def _extract_allowed_industries(
    value: str | None,
) -> list[dict]:

    if not value:
        return []

    value = str(value)

    matches = re.findall(
        r"\[([^\[\]]+?)/(\d+)\]",
        value,
    )

    results = []

    for name, code in matches:

        results.append({
            "name": name.strip(),
            "code": code.strip(),
        })

    return results


# --------------------------------
# 4. 공고 요구업종 ↔ LG CNS 등록업종 비교
# --------------------------------

def compare_bid_industries(
    bid_no: str,
    bid_order: str,
    notice_date: str,
    limits: list[dict] | None = None,
) -> dict:
    """
    공고가 요구하는 등록업종과
    공고일 당시 LG CNS가 보유한 업종을 비교한다.

    decision:
    - satisfied
    - not_satisfied
    - review
    """

    # ----------------------------
    # 나라장터 공고 업종 조건
    # ----------------------------

    if limits is None:
        limits = get_bid_license_limits(
            bid_no=bid_no,
            bid_order=bid_order,
        )

    # ----------------------------
    # 공고일 당시 유효한
    # LG CNS 등록업종
    # ----------------------------

    company_industries = (
        get_valid_company_industries(
            notice_date
        )
    )

    company_codes = {
        str(row["업종코드"]).strip()
        for row in company_industries
    }

    # ----------------------------
    # 공고에 등록업종 제한 자체가 없는 경우
    # ----------------------------

    if not limits:
        
        return {
        "bid_no": bid_no,
        "bid_order": bid_order,
        "notice_date": notice_date,

        "decision": "review",

        "reason":
            "면허제한정보 API에서 등록업종 조건을 "
            "확인하지 못했습니다. 공고서 또는 RFP의 "
            "입찰참가자격 조항을 추가 확인해야 합니다.",

        "requirements": [],

        "structured_license_info_found": False,
    }

    results = []

    complex_condition = False

    group_numbers = set()

    # ----------------------------
    # 공고 업종 조건 하나씩 비교
    # ----------------------------

    for item in limits:

        group_no = str(
            item.get(
                "lmtGrpNo",
                ""
            )
        ).strip()

        if group_no:
            group_numbers.add(
                group_no
            )

        # 기본 면허제한
        primary = _extract_industry_code(
            item.get(
                "lcnsLmtNm"
            )
        )

        # 허용 가능한 대체 업종
        allowed = (
            _extract_allowed_industries(
                item.get(
                    "permsnIndstrytyList"
                )
            )
        )

        candidates = []

        if primary:
            candidates.append(
                primary
            )

        candidates.extend(
            allowed
        )

        # 코드를 제대로 읽지 못한 경우
        if not candidates:

            complex_condition = True

            results.append({
                "group_no":
                    group_no or None,

                "required_name":
                    item.get(
                        "lcnsLmtNm"
                    ),

                "required_codes":
                    [],

                "matched_codes":
                    [],

                "company_has_industry":
                    None,

                "decision":
                    "review",

                "reason":
                    "업종코드를 자동 추출하지 못했습니다.",
            })

            continue

        required_codes = [
            candidate["code"]
            for candidate in candidates
        ]

        matched_codes = [
            code
            for code in required_codes
            if code in company_codes
        ]

        has_industry = (
            len(matched_codes) > 0
        )

        results.append({
            "group_no":
                group_no or None,

            "required_name":
                primary["name"]
                if primary
                else None,

            "required_code":
                primary["code"]
                if primary
                else None,

            "allowed_industries":
                allowed,

            "required_codes":
                required_codes,

            "matched_codes":
                matched_codes,

            "company_has_industry":
                has_industry,

            "decision":
                (
                    "satisfied"
                    if has_industry
                    else "not_satisfied"
                ),
        })

        # 허용 업종이 여러 개인 경우
        # 관계 해석이 필요할 수 있으므로
        # 최종 자동 판정은 보수적으로 처리
        if len(candidates) > 1:
            complex_condition = True

    # ----------------------------
    # 복수 제한그룹
    # ----------------------------

    if len(group_numbers) > 1:
        complex_condition = True

    # ----------------------------
    # 최종 판단
    # ----------------------------

    if complex_condition:

        overall_decision = "review"

        reason = (
            "복수 제한그룹 또는 복수 허용업종이 있어 "
            "조건 관계 확인이 필요합니다."
        )

    elif all(
        result["decision"]
        == "satisfied"
        for result in results
    ):

        overall_decision = "satisfied"

        reason = (
            "공고의 등록업종 조건을 "
            "LG CNS가 충족합니다."
        )

    elif any(
        result["decision"]
        == "not_satisfied"
        for result in results
    ):

        overall_decision = "not_satisfied"

        reason = (
            "LG CNS 등록업종 목록에서 "
            "요구 업종을 확인하지 못했습니다."
        )

    else:

        overall_decision = "review"

        reason = (
            "자동 판정하기 어려운 업종 조건입니다."
        )

    return {
        "bid_no":
            bid_no,

        "bid_order":
            bid_order,

        "notice_date":
            notice_date,

        "decision":
            overall_decision,

        "reason":
            reason,

        "requirements":
            results,

        "company_industry_count":
            len(company_industries),
    }