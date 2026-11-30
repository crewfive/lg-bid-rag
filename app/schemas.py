from typing import Literal
from pydantic import BaseModel, Field


class Notice(BaseModel):
    # 기본 식별 정보
    bid_no: str
    title: str
    agency: str

    # 금액 / 업무 구분
    amount: int | None = None

    # 부가세 (추정가격 + 부가세 = 공고서 사업금액)
    vat: int | None = None

    procurement_category: Literal[
        "용역",
        "물품",
        "공사",
        "기타"
    ] = "용역"

    notice_type: Literal[
        "경쟁",
        "수의",
        "기타"
    ] = "경쟁"

    # 재공고 관련
    is_rebid: bool = False
    has_previous_competitive: bool = False

    # 정보화사업 여부
    informatization: Literal[
        "예",
        "아니오",
        "값 없음",
        "확인 불가"
    ] = "확인 불가"

    # SW 사업 여부
    # 아직 판단하지 못한 경우 None
    is_sw_business: bool | None = None

    # -------------------------
    # 실제 나라장터 API 추가정보
    # -------------------------

    # 공고 차수
    bid_order: str | None = None

    # 등록공고 / 재공고 / 취소공고 등
    notice_kind: str | None = None

    # 이전 입찰공고번호
    previous_bid_no: str | None = None

    # 공고기관
    notice_agency: str | None = None

    # 공고일시
    notice_date: str | None = None

    # 입찰마감일시
    deadline: str | None = None

    # 전자입찰 / 직찰 / 전자시담 등
    bid_method: str | None = None

    # 일반경쟁 / 제한경쟁 / 수의계약 등
    contract_method: str | None = None

    # 나라장터 상세 페이지
    detail_url: str | None = None

    # 나라장터 분류정보
    classification_large: str | None = None
    classification_middle: str | None = None
    classification_name: str | None = None

    # 평가 비율
    tech_eval_rate: str | None = None
    price_eval_rate: str | None = None

    # 첨부파일
    file_1_name: str | None = None
    file_1_url: str | None = None

    file_2_name: str | None = None
    file_2_url: str | None = None

    file_3_name: str | None = None
    file_3_url: str | None = None

    # 첨부 4~10 (R1: 나라장터 API 첨부 1~10을 모두 받는다, 2026-11-29)
    file_4_name: str | None = None
    file_4_url: str | None = None
    file_5_name: str | None = None
    file_5_url: str | None = None
    file_6_name: str | None = None
    file_6_url: str | None = None
    file_7_name: str | None = None
    file_7_url: str | None = None
    file_8_name: str | None = None
    file_8_url: str | None = None
    file_9_name: str | None = None
    file_9_url: str | None = None
    file_10_name: str | None = None
    file_10_url: str | None = None


class ScreenFields(BaseModel):
    large_company_allowed: Literal[
        "예",
        "아니오",
        "칸 없음",
        "확인 불가"
    ] = "확인 불가"

    middle_market_product: Literal[
        "예",
        "아니오",
        "칸 없음",
        "확인 불가"
    ] = "확인 불가"

    exception_reason: str | None = None

    query_status: Literal[
    "success",
    "field_missing",
    "request_failed",
    "skipped"
] = "success"

class RuleHit(BaseModel):
    rule_id: str
    reason: str
    value: str | None = None


class FilterResult(BaseModel):
    decision: Literal[
        "pass",
        "excluded"
    ]

    hard_exclusions: list[RuleHit] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)

    needs_human_review: bool = False


class PreparedNotice(BaseModel):
    notice: Notice
    screen: ScreenFields
    filter: FilterResult
    agent_required: bool

class QuoteVerifyRequest(BaseModel):

    quote: str = Field(
        ...,
        min_length=2,
        description=(
            "RFP 원문에서 존재 여부를 "
            "확인할 인용문"
        ),
    )
    
# =========================================================
# Human Review 결과
# =========================================================


class HumanReviewRequest(BaseModel):
    """
    Agent가 판단 보류한 공고 등에 대해
    담당자가 직접 확인한 결과
    """

    decision: Literal[
        "continue",
        "exclude",
        "hold",
    ]

    reason: str

    # 검토자 이름
    reviewer: str | None = None

    # 담당자가 보완한 회사 정보 등
    # (에이전트에는 HumanReview.supplement로 전달)
    reviewer_note: str | None = None
    
# =========================================================
# 최종 Human 결정
# =========================================================

class FinalDecisionRequest(BaseModel):
    """
    1차 검토 의견까지 완료된 공고에 대한
    담당자/팀장의 최종 결정
    """

    # 담당자 결정
    decision: Literal[
        "proceed",
        "hold",
        "exclude",
    ] = Field(
        ...,
        description="proceed: 정밀 검토 진행 / hold: 보류 / exclude: 제외",
    )

    # 의견
    reason: str = Field(
        ...,
        description="결정 의견",
    )

    # 결정자 이름
    decided_by: str = Field(
        ...,
        min_length=1,
        description="결정자 이름",
    )

    reviewer_note: str | None = Field(
        default=None,
        description="추가 메모",
    )


# =========================================================
# 재분석 요청
# =========================================================

class ReanalyzeRequestBody(BaseModel):
    """
    담당자가 지정 단계부터 다시 분석을 요청
    """

    # ELIGIBILITY / RFP_ANALYSIS / FITNESS
    from_stage: Literal[
        "ELIGIBILITY",
        "RFP_ANALYSIS",
        "FITNESS",
    ]

    reason: str

    requested_by: str | None = None
