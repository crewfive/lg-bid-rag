"""API 서버 ↔ 에이전트 모듈 계약 (에이전트인터페이스_v1.md).

app(API 서버)과 agent(에이전트 모듈)가 함께 쓴다. 분석 결과는 AnalysisResult 하나로 통일한다.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_serializer


class _Model(BaseModel):
    model_config = ConfigDict(use_enum_values=False)


# ---------------------------------------------------------------- enums


class Mode(StrEnum):
    OPERATION = "OPERATION"
    EVALUATION = "EVALUATION"


class NoticeKind(StrEnum):
    PPS = "PPS"
    SELF = "SELF"


class NoticeType(StrEnum):
    NEW = "NEW"
    CORRECTION = "CORRECTION"
    REISSUE = "REISSUE"


class WorkType(StrEnum):
    SERVICE = "SERVICE"


class ScreenValue(StrEnum):
    YES = "YES"
    NO = "NO"
    SEE_NOTICE = "SEE_NOTICE"
    EMPTY = "EMPTY"
    NO_FIELD = "NO_FIELD"
    ALLOWED = "ALLOWED"
    NOT_ALLOWED = "NOT_ALLOWED"


class Stage(StrEnum):
    ELIGIBILITY = "ELIGIBILITY"
    RFP_ANALYSIS = "RFP_ANALYSIS"
    FITNESS = "FITNESS"


class Status(StrEnum):
    RUNNING = "RUNNING"
    WAITING_HUMAN = "WAITING_HUMAN"
    EARLY_EXIT = "EARLY_EXIT"
    DONE = "DONE"
    FAILED = "FAILED"


class AiOpinion(StrEnum):
    RECOMMEND_REVIEW = "RECOMMEND_REVIEW"
    HOLD = "HOLD"
    RECOMMEND_EXCLUDE = "RECOMMEND_EXCLUDE"


class Overall(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    NEEDS_CHECK = "NEEDS_CHECK"


class ConditionItem(StrEnum):
    LARGE_COMPANY = "LARGE_COMPANY"
    INDUSTRY = "INDUSTRY"
    SME_COMPETITION = "SME_COMPETITION"
    JOINT_CONTRACT = "JOINT_CONTRACT"
    OTHER = "OTHER"


class Match(StrEnum):
    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    DOC_PRIORITY = "DOC_PRIORITY"
    UNVERIFIABLE = "UNVERIFIABLE"


class Verdict(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    NEEDS_CHECK = "NEEDS_CHECK"
    PENDING = "PENDING"
    SKIPPED = "SKIPPED"


class EvidenceSource(StrEnum):
    NOTICE_DOC = "NOTICE_DOC"
    RFP = "RFP"
    SCREEN = "SCREEN"
    FILE_NAME = "FILE_NAME"
    HUMAN = "HUMAN"
    BID_RESULT = "BID_RESULT"
    HEADER = "HEADER"


class AttachmentKind(StrEnum):
    NOTICE_DOC = "NOTICE_DOC"
    RFP = "RFP"
    ETC = "ETC"


class ParseStatus(StrEnum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class Domain(StrEnum):
    JUDICIAL = "JUDICIAL"
    AI_INTELLIGENT = "AI_INTELLIGENT"
    ISP_ISMP = "ISP_ISMP"
    NON_SW = "NON_SW"


class FitnessOpinion(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class CriterionResult(StrEnum):
    MET = "MET"
    NOT_MET = "NOT_MET"
    NEEDS_CHECK = "NEEDS_CHECK"


class HumanVerdict(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    UNCONFIRMED = "UNCONFIRMED"


class ErrorCode(StrEnum):
    LLM_ERROR = "LLM_ERROR"
    LLM_TIMEOUT = "LLM_TIMEOUT"
    EXTERNAL_API_ERROR = "EXTERNAL_API_ERROR"
    INVALID_REQUEST = "INVALID_REQUEST"
    INTERNAL_ERROR = "INTERNAL_ERROR"


# ---------------------------------------------------------------- 입력


class Notice(_Model):
    bid_no: str
    bid_ord: str = "000"
    biz_no: str | None = None
    name: str
    org: str
    demand_org: str | None = None
    notice_kind: NoticeKind
    notice_type: NoticeType
    contract_method: str | None = None
    work_type: WorkType = WorkType.SERVICE
    amount: int | None = None  # 추정가격 (부가세 제외)
    vat: int | None = None  # 부가세. 있으면 amount + vat 을 사업금액으로 쓴다
    item_name: str | None = None  # 세부품명 (나라장터 pubPrcrmntClsfcNm, 예: 정보시스템개발서비스)
    item_category: str | None = None  # 세부품명의 대분류 (나라장터 pubPrcrmntLrgClsfcNm, 예: ICT 서비스)
    period: str | None = None
    posted_at: datetime
    deadline_at: datetime | None = None
    source_url: str | None = None


class ScreenValues(_Model):
    large_company_allowed: ScreenValue
    is_info_project: ScreenValue
    sme_competition_product: ScreenValue
    industry_restriction: ScreenValue
    industry_restriction_text: str | None = None
    joint_contract: ScreenValue
    evaluation_method: str | None = None
    tech_price_ratio: str | None = None


class Attachment(_Model):
    file_id: str
    file_name: str
    url: str


class FilterFlag(_Model):
    code: str
    message: str


class RelatedNotice(_Model):
    notice_id: str
    bid_no: str
    bid_ord: str = "000"
    notice_type: NoticeType
    posted_at: datetime
    eligibility_overall: Overall | None = None


class Restored(_Model):
    rule_id: str
    reason: str


class IndustryCheck(_Model):
    """업종제한 코드 판정 (면허제한정보 API ↔ 회사 등록업종). 있으면 LLM 대신 이 값을 쓴다."""
    verdict: Verdict
    reason: str


class AnalyzeRequest(_Model):
    request_id: str
    notice_id: str
    mode: Mode
    notice: Notice
    screen_values: ScreenValues
    attachments: list[Attachment] = Field(default_factory=list)
    filter_flags: list[FilterFlag] = Field(default_factory=list)
    related_notices: list[RelatedNotice] = Field(default_factory=list)
    industry_check: IndustryCheck | None = None
    restored: Restored | None = None


class HumanReview(_Model):
    verdict: HumanVerdict
    reason: str | None = None
    reviewer: str | None = None
    reviewed_at: datetime
    supplement: str | None = None


# ---------------------------------------------------------------- 출력


class Evidence(_Model):
    source: EvidenceSource
    file_id: str | None = None
    page: int | None = None
    quote: str | None = None
    label: str
    verified: bool = True  # 인용 대조 결과. 응답에는 미검증(false)일 때만 나온다

    @model_serializer(mode="wrap")
    def _omit_verified_when_true(self, handler):
        data = handler(self)
        if data.get("verified") is True:
            del data["verified"]
        return data


class AttachmentResult(_Model):
    file_id: str
    file_name: str
    url: str | None = None  # 원본 파일 다운로드 링크 (입력 attachments[].url을 그대로 전달)
    kind: AttachmentKind
    parse_status: ParseStatus
    page_count: int | None = None
    fail_reason: str | None = None


class Condition(_Model):
    item: ConditionItem
    item_label: str
    screen_value: ScreenValue | None = Field(default=None, exclude=True)  # screen_text의 코드값. 응답에서 제외
    screen_text: str | None = None  # 상세 화면 값 (표시용 한글)
    doc_text: str | None = None  # 공고서 본문 칸에 그대로 표시. 근거 인용·AI 요약·확인 필요 사유 중 하나
    match: Match | None = None
    verdict: Verdict
    signal_code: str | None = Field(default=None, exclude=True)  # 자격확인_2026 신호 코드. 응답에서 제외
    evidence: Evidence | None = None


class Eligibility(_Model):
    overall: Overall
    unconfirmed: bool = False
    early_exit_reason: str | None = None
    waiting_reason: str | None = None
    human_review: HumanReview | None = None
    conditions: list[Condition] = Field(default_factory=list)


class TextItem(_Model):
    text: str
    evidence: Evidence | None = None


class Budget(_Model):
    amount: int | None = None
    vat_included: bool = True
    evidence: Evidence | None = None


class RfpSummary(_Model):
    scope: TextItem
    period: TextItem
    budget: Budget
    staffing: TextItem
    track_record: TextItem
    evaluation: TextItem
    cautions: TextItem
    domains: list[Domain] = Field(default_factory=list)


class CriterionResultItem(_Model):
    criterion_id: str
    criterion: str
    result: CriterionResult
    basis: str
    evidence: Evidence | None = None
    few_samples: bool = False


class CountPair(_Model):
    bid_count: int
    win_count: int
    notice_count: int = 0  # 센 과거 공고 수 (점수의 표본 기준)


class SimilarProjects(CountPair):
    label: str | None = None


class History(_Model):
    sample_size: int = 0
    same_org: CountPair | None = None
    similar_projects: SimilarProjects | None = None
    basis: str | None = None


class Incumbent(_Model):
    name: str
    is_us: bool
    prev_bid_no: str | None = None


class Competition(_Model):
    sample_size: int = 0
    avg_bidders: float | None = None
    incumbent: Incumbent | None = None
    top_competitors: list[str] | None = None
    basis: str | None = None


class SimilarCase(_Model):
    bid_no: str
    name: str
    result: str
    why_similar: str
    why_not_followed: str | None = None


class Fitness(_Model):
    opinion: FitnessOpinion
    opinion_summary: str
    criteria: list[CriterionResultItem] = Field(default_factory=list)
    history: History = Field(default_factory=History)
    competition: Competition = Field(default_factory=Competition)
    similar_cases: list[SimilarCase] = Field(default_factory=list)


class FactItem(_Model):
    """화면에 보여 줄 사실 한 줄. 점수·평가어 없이 공고 사실과 기준표 대조값만 담는다."""

    key: str
    label: str
    fact: str  # 이 공고(또는 개찰결과)의 사실
    reference: str | None = None  # 기준표_2026 대조값 또는 데이터 출처
    result: CriterionResult | None = None  # 적합도 기준(C1~C5) 해당 여부만
    evidence: Evidence | None = None
    few_samples: bool = False


class FitSummary(_Model):
    """프론트용 적합도 요약. 사실로 확인 가능한 항목 + 최종 점수만 담는다.

    A 적합도 / B 과거 이력 / C 경쟁 강도의 항목별 집계 점수는 넣지 않고 로그로만 남긴다 (2026-10-11 회의 결정).
    """

    criteria: list[FactItem] = Field(default_factory=list)  # 기준표_2026 적합도 기준 C1~C5
    history: list[FactItem] = Field(default_factory=list)  # 과거 이력
    competition: list[FactItem] = Field(default_factory=list)  # 경쟁 환경
    limits: list[str] = Field(default_factory=list)  # 자료의 한계 (사례 수, 표본 부족)
    score: float | None = None  # 최종 점수 (100점 환산). 계산할 데이터가 없으면 None
    score_provisional: bool = False  # 자격 미확정 등으로 잠정 점수면 True


class Question(_Model):
    question_id: str
    question: str
    source_item: str
    source_label: str | None = None


class AgentError(_Model):
    code: ErrorCode
    message: str
    stage: Stage | None = None
    retryable: bool = False


class Meta(_Model):
    """화면에 쓰는 값만 담는다. 버전·시작/종료 시각은 로그로 남긴다 (service._log_meta)."""

    bid_result_queried_at: datetime | None = None  # 개찰결과 조회일 (점수 산정 방식의 '데이터 출처' 표시)


class NoticeInfo(_Model):
    """화면 상단·목록에 쓰는 공고 기본 정보. 입력 notice를 그대로 돌려준다."""

    bid_no: str
    bid_ord: str = "000"
    name: str
    org: str  # 수요기관 (demand_org가 있으면 그것, 없으면 공고기관)
    amount: int | None = None  # 원 단위
    period: str | None = None
    deadline_at: datetime | None = None  # D-day는 화면에서 계산
    source_url: str | None = None  # 공고 원문 바로가기

    @classmethod
    def from_notice(cls, n: Notice) -> NoticeInfo:
        return cls(bid_no=n.bid_no, bid_ord=n.bid_ord, name=n.name, org=n.demand_org or n.org,
                   amount=n.amount, period=n.period, deadline_at=n.deadline_at, source_url=n.source_url)


class AnalysisResult(_Model):
    notice_id: str
    notice: NoticeInfo | None = None
    status: Status
    stage: Stage
    ai_opinion: AiOpinion | None = None
    reason_summary: str | None = None
    attachments: list[AttachmentResult] = Field(default_factory=list)
    eligibility: Eligibility | None = None
    rfp_summary: RfpSummary | None = None
    fitness: Fitness | None = None
    fit_summary: FitSummary | None = None  # status = DONE일 때만
    questions: list[Question] | None = None
    error: AgentError | None = None
    meta: Meta = Field(default_factory=Meta)


class ResumeRequest(_Model):
    request_id: str
    analyze_request: AnalyzeRequest
    previous_result: AnalysisResult
    human_review: HumanReview


class ReanalyzeRequest(_Model):
    request_id: str
    analyze_request: AnalyzeRequest
    previous_result: AnalysisResult
    from_stage: Stage
    reason: str
    requested_by: str | None = None


class ProgressEvent(_Model):
    request_id: str
    notice_id: str
    stage: Stage
    status: Status = Status.RUNNING
    message: str
    at: datetime
