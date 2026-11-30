from app.schemas import PreparedNotice

from app.services.industry import (
    compare_bid_industries,
)

from app.services.document_reader import (
    read_notice_rfp_structured,
)

from app.services.case_filter import (
    filter_reference_cases,
)

from app.services.case_repository import (
    load_qualification_rules,
    load_qualification_cases,
    load_suitability_criteria,
    load_suitability_cases,
)

from app.services.history import (
    trace_business_chain,
)


def _get_attachments(notice):
    """
    공고에 포함된 첨부파일 정보를 리스트로 정리한다.
    """

    files = [
        (notice.file_1_name, notice.file_1_url),
        (notice.file_2_name, notice.file_2_url),
        (notice.file_3_name, notice.file_3_url),
    ]

    attachments = []

    for name, url in files:
        if name and url:
            attachments.append(
                {
                    "name": name,
                    "url": url,
                }
            )

    return attachments


def _find_file(notice, keywords):
    """
    파일명에 특정 키워드가 들어간 첨부파일을 찾는다.
    """

    files = [
        (notice.file_1_name, notice.file_1_url),
        (notice.file_2_name, notice.file_2_url),
        (notice.file_3_name, notice.file_3_url),
    ]

    for name, url in files:

        if not name or not url:
            continue

        lower_name = name.lower()

        for keyword in keywords:

            if keyword.lower() in lower_name:
                return {
                    "name": name,
                    "url": url,
                }

    return None


def _get_industry_check(notice):
    """
    공고가 요구하는 등록업종과
    공고 게시일 당시 LG CNS 등록업종을 비교한다.

    조회 실패나 공고일 누락이 있어도
    Agent 입력 전체가 실패하지 않도록
    review 상태로 반환한다.
    """

    # 공고일이 없는 경우
    if not notice.notice_date:

        return {
            "bid_no": notice.bid_no,
            "bid_order": notice.bid_order or "000",
            "notice_date": None,
            "decision": "review",
            "reason":
                "공고 게시일이 없어 "
                "LG CNS 등록업종의 유효 여부를 "
                "판단할 수 없습니다.",
            "requirements": [],
            "structured_license_info_found": False,
        }

    try:

        return compare_bid_industries(
            bid_no=notice.bid_no,
            bid_order=notice.bid_order or "000",
            notice_date=notice.notice_date,
        )

    except Exception as e:

        return {
            "bid_no": notice.bid_no,
            "bid_order": notice.bid_order or "000",
            "notice_date": notice.notice_date,
            "decision": "review",
            "reason":
                "등록업종 조회 또는 비교 중 오류가 발생하여 "
                "자동 판정하지 않았습니다.",
            "requirements": [],
            "structured_license_info_found": False,
            "error": str(e),
        }

def _get_rfp_document(notice):
    """
    현재 공고 또는 관련 이전 공고에서 RFP를 찾아
    page/chunk 단위로 구조화한다.

    파싱 실패 시에도 Agent 입력 전체가 실패하지 않고
    review 가능한 상태로 반환한다.
    """

    try:
        result = read_notice_rfp_structured(
            notice
        )

    except Exception as e:
        return {
            "success": False,
            "source_bid_no": None,
            "source_relation": None,
            "version_index": None,
            "location_type": None,
            "units": [],
            "error": str(e),
        }

    if not result.get("success"):
        return {
            "success": False,
            "source_bid_no":
                result.get("source_bid_no"),

            "source_relation":
                result.get("source_relation"),

            "version_index":
                result.get("version_index"),

            "filename":
                result.get("filename"),

            "location_type":
                result.get("location_type"),

            "units": [],

            "error":
                result.get("error")
                or "RFP 문서를 구조화하지 못했습니다.",
        }

    return {
        "success": True,

        # 실제 어느 공고의 문서를 사용했는지
        "source_bid_no":
            result.get("source_bid_no"),

        "source_bid_order":
            result.get("source_bid_order")
            or notice.bid_order
            or "000",

        # current / previous_1 / previous_2 ...
        "source_relation":
            result.get("source_relation"),

        # 현재=0, 이전1=1 ...
        "version_index":
            result.get("version_index"),

        "filename":
            result.get("filename"),

        "extension":
            result.get("extension"),

        # PDF → page
        # HWP/HWPX → page 또는 chunk
        "location_type":
            result.get("location_type"),

        "unit_count":
            result.get("unit_count"),

        "text_length":
            result.get("text_length"),

        # page/chunk별 실제 텍스트
        "units":
            result.get("units", []),

        # 현재/이전 문서 버전 관계
        "document_versions":
            result.get(
                "document_versions",
                [],
            ),
    }
    
# =========================================================
# 참고 사례 exclusion 이유 요약
# =========================================================

def _count_exclusion_reasons(
    excluded_cases: list[dict],
) -> dict:
    """
    제외된 사례의 이유를 건수로만 요약한다.

    제외 사례의 실제 내용은 Agent에게 전달하지 않는다.
    """

    counts = {}

    for case in excluded_cases:

        reason = (
            case.get(
                "exclude_reason"
            )
            or "UNKNOWN"
        )

        counts[reason] = (
            counts.get(
                reason,
                0,
            )
            + 1
        )

    return counts


# =========================================================
# 자격 사례 CrewAI용 축약
# =========================================================

def _compact_qualification_case(
    case: dict,
) -> dict:
    """
    자격 Agent가 실제로 참고할 필드만 전달한다.
    """

    return {
        "bid_no":
            case.get(
                "bid_no"
            ),

        "business_id":
            case.get(
                "business_id"
            ),

        "business_name":
            case.get(
                "business_name"
            ),

        "case_date":
            case.get(
                "case_date"
            ),

        "notice_round":
            case.get(
                "notice_round"
            ),

        "agency":
            case.get(
                "agency"
            ),

        "amount_100m":
            case.get(
                "amount_100m"
            ),

        "informatization":
            case.get(
                "informatization"
            ),

        "middle_market_product":
            case.get(
                "middle_market_product"
            ),

        "large_company_exception":
            case.get(
                "large_company_exception"
            ),

        "decision":
            case.get(
                "decision"
            ),

        "signals":
            case.get(
                "signals",
                [],
            ),

        "evidence_location":
            case.get(
                "evidence_location"
            ),

                "evidence_quote":
            case.get(
                "evidence_quote"
            ),

        # 실제 운영에서 같은 사업의
        # 이전 공고를 참고하는 경우
        "same_business_reference":
            case.get(
                "same_business_reference",
                False,
            ),

        # 이전 차수의 자격판정을
        # 현재 차수 자격의 직접 근거로
        # 사용하지 않도록 제한
        "usage_restriction":
            case.get(
                "usage_restriction"
            ),
    }


# =========================================================
# 적합도 사례 CrewAI용 축약
# =========================================================

def _compact_suitability_case(
    case: dict,
) -> dict:
    """
    적합도 Agent가 실제로 참고할 필드만 전달한다.
    """

    return {
        "case_id":
            case.get(
                "case_id"
            ),

        "business_id":
            case.get(
                "business_id"
            ),

        "business_name":
            case.get(
                "business_name"
            ),

        "case_date":
            case.get(
                "case_date"
            ),

        "first_notice_date":
            case.get(
                "first_notice_date"
            ),

        "agency":
            case.get(
                "agency"
            ),

        "item_name":
            case.get(
                "item_name"
            ),

        "amount_100m":
            case.get(
                "amount_100m"
            ),

        "field":
            case.get(
                "field"
            ),

        "lg_result":
            case.get(
                "lg_result"
            ),

        "lg_bid":
            case.get(
                "lg_bid"
            ),

        "award_method":
            case.get(
                "award_method"
            ),

        "winner":
            case.get(
                "winner"
            ),

        "feature_judicial":
            case.get(
                "feature_judicial"
            ),

        "feature_ai":
            case.get(
                "feature_ai"
            ),

        "feature_isp_ismp":
            case.get(
                "feature_isp_ismp"
            ),

                "feature_non_sw":
            case.get(
                "feature_non_sw"
            ),

        "same_business_reference":
            case.get(
                "same_business_reference",
                False,
            ),

        "usage_restriction":
            case.get(
                "usage_restriction"
            ),
    }


# =========================================================
# 실제 참고 사례 생성
# =========================================================

def _get_reference_data(
    notice,
) -> dict:
    """
    현재 공고 게시시점을 기준으로

    1. 동일 business_id 제외
    2. 현재 공고와 같거나 이후 데이터 제외

    를 적용한 뒤 CrewAI용 참고자료를 만든다.
    """

    # --------------------------------
    # 자격 사례 31건 로딩
    # --------------------------------

    qualification_cases = (
        load_qualification_cases(
            enrich_metadata=True
        )
    )
    
    qualification_filtered = (
        filter_reference_cases(
            current_notice=
                notice,

            cases=
                qualification_cases,

            mode="operational",
        )
    )

    # --------------------------------
    # 적합도 사례 18건 로딩
    # --------------------------------

    suitability_cases = (
        load_suitability_cases(
            enrich_business_id=True
        )
    )
    
    suitability_filtered = (
        filter_reference_cases(
            current_notice=
                notice,

            cases=
                suitability_cases,

            mode="operational",
        )
    )

    # --------------------------------
    # Agent에게는 usable_cases만 전달
    # --------------------------------

    qualification_usable = [
        _compact_qualification_case(
            case
        )
        for case
        in qualification_filtered[
            "usable_cases"
        ]
    ]

    suitability_usable = [
        _compact_suitability_case(
            case
        )
        for case
        in suitability_filtered[
            "usable_cases"
        ]
    ]

    # --------------------------------
    # 최종 CrewAI 참고자료
    # --------------------------------

    return {
                "leakage_policy": {
            "mode":
                "operational",

            "same_business_excluded":
                False,

            "same_business_previous_reference_allowed":
                True,

            "same_business_previous_eligibility_reuse":
                False,

            "future_or_current_data_excluded":
                True,

            "qualification_case_date_basis":
                "notice_date",

            "suitability_case_date_basis":
                "outcome_date",
        },

        "qualification": {
            "rules":
                load_qualification_rules(),

            "input_case_count":
                qualification_filtered[
                    "input_case_count"
                ],

            "usable_case_count":
                qualification_filtered[
                    "usable_case_count"
                ],

            "excluded_case_count":
                qualification_filtered[
                    "excluded_case_count"
                ],

            "excluded_reason_counts":
                _count_exclusion_reasons(
                    qualification_filtered[
                        "excluded_cases"
                    ]
                ),

            "cases":
                qualification_usable,
        },

        "suitability": {
            "criteria":
                load_suitability_criteria(),

            "input_case_count":
                suitability_filtered[
                    "input_case_count"
                ],

            "usable_case_count":
                suitability_filtered[
                    "usable_case_count"
                ],

            "excluded_case_count":
                suitability_filtered[
                    "excluded_case_count"
                ],

            "excluded_reason_counts":
                _count_exclusion_reasons(
                    suitability_filtered[
                        "excluded_cases"
                    ]
                ),

            "cases":
                suitability_usable,
        },
    }
    
def build_agent_payload(
    prepared: PreparedNotice,
) -> dict:
    """
    FastAPI Pipeline 결과를
    CrewAI가 사용하기 쉬운 JSON 형태로 변환한다.
    """

    notice = prepared.notice
    
        # -------------------------
    # 현재 공고의 사업 연결 정보
    # -------------------------

    business_context = (
        trace_business_chain(
            notice
        )
    )
    
    reference_data = (
        _get_reference_data(
            notice
        )
    )
        
    screen = prepared.screen
    filter_result = prepared.filter

    # -------------------------
    # 입찰공고문 찾기
    # -------------------------

    notice_file = _find_file(
        notice,
        [
            "입찰공고",
            "공고서",
            "공고문",
        ],
    )

    # -------------------------
    # 제안요청서 찾기
    #
    # 제안요청서 우선,
    # 없으면 과업지시서/과업내용서 사용
    # -------------------------

    rfp_file = _find_file(
        notice,
        [
            "제안요청서",
            "rfp",
            "과업지시서",
            "과업내용서",
        ],
    )

    # -------------------------
    # 등록업종 비교
    # -------------------------

    industry_check = _get_industry_check(
        notice
    )
    
    rfp_document = _get_rfp_document(
    notice
)

    # -------------------------
    # CrewAI 입력 JSON
    # -------------------------

    return {

        # -------------------------
        # 기본 공고 정보
        # -------------------------

        "bid_no":
            notice.bid_no,

        "bid_order":
            notice.bid_order,
            
                "business": {
            "business_id":
                business_context.get(
                    "business_id"
                ),

            "resolved":
                business_context.get(
                    "resolved",
                    False,
                ),

            "root_bid_no":
                business_context.get(
                    "root_bid_no"
                ),

            "business_chain":
                business_context.get(
                    "chain",
                    [],
                ),

            "depth":
                business_context.get(
                    "depth"
                ),

            "reason":
                business_context.get(
                    "reason"
                ),
        },

        "title":
            notice.title,

        "agency":
            notice.agency,

        "notice_agency":
            notice.notice_agency,

        "amount":
            notice.amount,

        # -------------------------
        # 입찰 정보
        # -------------------------

        "notice_kind":
            notice.notice_kind,

        "notice_type":
            notice.notice_type,

        "contract_method":
            notice.contract_method,

        "bid_method":
            notice.bid_method,

        "is_rebid":
            notice.is_rebid,

        "previous_bid_no":
            notice.previous_bid_no,

        "has_previous_competitive":
            notice.has_previous_competitive,

        "notice_date":
            notice.notice_date,

        "deadline":
            notice.deadline,

        # -------------------------
        # 사업 분류
        # -------------------------

        "classification_large":
            notice.classification_large,

        "classification_middle":
            notice.classification_middle,

        "classification_name":
            notice.classification_name,

        "informatization":
            notice.informatization,

        "is_sw_business":
            notice.is_sw_business,

        # -------------------------
        # 평가 비율
        # -------------------------

        "tech_eval_rate":
            notice.tech_eval_rate,

        "price_eval_rate":
            notice.price_eval_rate,

        # -------------------------
        # 나라장터 화면 조회 결과
        # -------------------------

        "large_company_allowed":
            screen.large_company_allowed,

        "middle_market_product":
            screen.middle_market_product,

        "exception_reason":
            screen.exception_reason,

        "screen_query_status":
            screen.query_status,

        # -------------------------
        # 등록업종 비교 결과
        # -------------------------

        "industry_check":
            industry_check,
            
                # -------------------------
        # 프로토타입 자격평가 정책
        # -------------------------

        "evaluation_policy": {
            # 현재 프로토타입에서는
            # LG CNS가 요구 실적을 충족한다고 가정
            "performance_requirement":
                "assumed_satisfied_for_prototype",

            # 공동수급 조건은 자격판정 기준이 아니라
            # 참고사항으로만 전달
            "joint_venture_requirement":
                "reference_only",

            # 이전 공고 자격판정은
            # 현재 차수 자격의 직접 근거로 재사용 금지
            "previous_notice_eligibility":
                "reference_only_not_current_evidence",
        },
            
            # -------------------------
# RFP 구조화 결과
# -------------------------

"rfp_document":
    rfp_document,
    
    "reference_data":
    reference_data,
            
    
        # -------------------------
        # 규칙 필터 결과
        # -------------------------

        "filter_decision":
            filter_result.decision,

        "hard_exclusions": [
            {
                "rule_id":
                    hit.rule_id,

                "reason":
                    hit.reason,

                "value":
                    hit.value,
            }
            for hit
            in filter_result.hard_exclusions
        ],

        "flags":
            filter_result.flags,

        "needs_human_review":
            filter_result.needs_human_review,

        # -------------------------
        # URL / 첨부파일
        # -------------------------

        "detail_url":
            notice.detail_url,

        "notice_file":
            notice_file,

        "rfp_file":
            rfp_file,

        "attachments":
            _get_attachments(notice),
    }