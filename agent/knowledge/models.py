"""자격확인_2026 / 기준표_2026 엑셀을 읽은 결과 모델."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel


class EligibilitySignal(BaseModel):
    group: str  # 가능 / 불가 / 판단 보류
    code: str  # 가능-1 ...
    signal: str
    example: str
    cases_2026: str
    case_count: int


class EligibilityCase(BaseModel):
    # 화면·사업 정보 6칸은 R3 새 후보 선례에 없을 수 있다(None = 미기재). 자격확인 시트 사례는 모두 채워져 있다
    biz_seq: int | None = None  # 엑셀 '사업번호' 칸 (같은 사업 묶음 키)
    name: str
    bid_no: str
    is_reissue: bool | None = None
    org: str
    amount_eok: float | None = None
    info_project: str | None = None
    sme_product: str | None = None
    screen_large_company: str | None = None
    verdict: str  # 가능 / 불가 / 판단 보류
    signal_codes: list[str]
    evidence_location: str
    evidence_text: str
    # R3 선례만 채운다(자격확인 시트 사례는 None → 프롬프트가 원본과 같다)
    case_id: str | None = None  # R3 결과 id. 판정 로그에 쓴 선례로 남는다
    summary: str | None = None  # 검수된 선례 요약
    scope_limitations: list[str] | None = None  # None = 적용 범위 미확인, [] = 검수자가 제한 없음으로 확인
    evidence_verified: bool | None = None  # False = 근거 문장이 원문 대조 전


class FitnessCriterion(BaseModel):
    criterion_id: str  # C1 ~ C5 (시트 순서)
    name: str
    bid_ratio: str  # LG가 응찰한 사업 중
    no_bid_ratio: str  # 응찰 안 한 사업 중
    how_to_use: str
    few_samples: bool


class ProjectCase(BaseModel):
    name: str
    org: str
    item: str
    amount_eok: float
    domains_label: str
    lg_result: str  # 낙찰 / 참여했지만 떨어짐 / 가능했지만 안 함
    win_method: str
    final_winner: str
    history: str
    lg_bid: bool
    judicial: bool
    ai: bool
    isp: bool
    non_sw: bool
    bid_nos: list[str]
    first_posted: date | None


class Knowledge(BaseModel):
    signals: list[EligibilitySignal]
    eligibility_cautions: list[str]
    eligibility_cases: list[EligibilityCase]
    criteria: list[FitnessCriterion]
    fitness_rules: list[str]
    project_cases: list[ProjectCase]
    eligibility_version: str = "자격확인_2026 v1"
    criteria_version: str = "기준표_2026 v1"
