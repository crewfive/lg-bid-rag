"""요구사항 분석 Agent 출력 (LLM이 채우는 Draft 모델)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from agent.agents.evidence import DraftEvidence, coerce
from contracts.schemas import Domain


class DraftText(BaseModel):
    text: str = Field(description="내용. 문서에 없으면 '기재 없음'")
    evidence: DraftEvidence | None = None


class DraftBudget(BaseModel):
    amount: int | None = Field(default=None, description="원 단위 정수 (부가세 포함)")
    vat_included: bool = True
    evidence: DraftEvidence | None = None


class DomainTag(BaseModel):
    domain: Domain
    basis: str


class RequirementsDraft(BaseModel):
    scope: DraftText
    period: DraftText
    budget: DraftBudget
    staffing: DraftText
    track_record: DraftText
    evaluation: DraftText
    cautions: DraftText
    domains: list[DomainTag] = Field(default_factory=list)

    @field_validator("budget", mode="before")
    @classmethod
    def _budget(cls, v):
        """LLM이 budget을 객체가 아니라 숫자(예: 120000000)나 문자열로 내는 경우 (춘해 실제 실행에서 분석 실패)."""
        if v is None:
            return {}
        if isinstance(v, bool):
            return {}
        if isinstance(v, (int, float)):
            return {"amount": int(v)}
        if isinstance(v, str):
            digits = "".join(ch for ch in v if ch.isdigit())
            return {"amount": int(digits)} if digits else {}
        return v

    @field_validator("scope", "period", "staffing", "track_record", "evaluation", "cautions", mode="before")
    @classmethod
    def _text(cls, v):
        """LLM이 객체 대신 글자만 낸 경우 {'text': …}로 감싼다."""
        if v is None:
            return {"text": "기재 없음"}
        if isinstance(v, str):
            return {"text": v or "기재 없음"}
        return v

    @field_validator("domains", mode="before")
    @classmethod
    def _domains(cls, v):
        if not isinstance(v, list):
            return []
        return [d for d in v if not isinstance(d, dict) or coerce(d.get("domain"), Domain, None) is not None]


REQUIREMENT_FIELDS = ("scope", "period", "budget", "staffing", "track_record", "evaluation", "cautions")
