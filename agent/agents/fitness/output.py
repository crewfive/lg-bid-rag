"""적합도 검토 Agent 출력 (LLM이 채우는 Draft 모델)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from agent.agents.evidence import DraftEvidence, coerce
from contracts.schemas import CriterionResult


class DraftCriterion(BaseModel):
    criterion_id: str = Field(description="C1~C5")
    result: CriterionResult = Field(description="MET 또는 NOT_MET (확인 필요 없음)")
    basis: str
    evidence: DraftEvidence | None = None

    @field_validator("result", mode="before")
    @classmethod
    def _result(cls, v):
        # 적합도 기준은 충족/미충족 둘뿐이다. 충족이 아니면(확인 필요·알 수 없는 값 포함) 미충족으로 본다
        r = coerce(v, CriterionResult, CriterionResult.NOT_MET)
        return CriterionResult.MET if r is CriterionResult.MET else CriterionResult.NOT_MET


class DraftSimilarCase(BaseModel):
    bid_no: str
    why_similar: str = Field(description="이번 공고와 겹치는 과업·대상과 다른 점(규모·기관·범위)을 구체적으로 한 문장")
    why_not_followed: str | None = Field(
        default=None,
        description="이번 공고에 주는 시사점 한 문장: 이 사례의 결과(낙찰사·응찰 수·LG 참여 여부)가 이번 응찰 판단에 어떤 의미인지. "
                    "기록에 없는 사정(LG가 왜 응찰하지 않았는지 등)은 추측하지 않는다")


class DraftQuestion(BaseModel):
    question: str
    source_item: str = Field(description="관련 기준(C1~C5) 또는 요구사항 항목(staffing 등)")


class FitnessDraft(BaseModel):
    """등급(높음/보통/낮음)은 LLM이 내지 않는다. 기준별 판정으로 코드가 종합 점수를 계산해 정한다 (score.grade)."""

    opinion_summary: str
    criteria: list[DraftCriterion]
    similar_cases: list[DraftSimilarCase] = Field(default_factory=list)
    questions: list[DraftQuestion] = Field(default_factory=list)


class FitnessSummaryDraft(BaseModel):
    """점수·등급이 정해진 뒤 담당자에게 보이는 해석 요약. 등급은 바꾸지 않는다."""

    summary: str = Field(description="2~3문장. 등급이 나온 핵심 이유 → 과거 유사 사업·경쟁이 주는 의미 → 담당자가 먼저 확인할 것")
