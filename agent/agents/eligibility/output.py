"""자격 판정 Agent 출력 (LLM이 채우는 Draft 모델)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from agent.agents.evidence import DraftEvidence, coerce
from contracts.schemas import ConditionItem


class DraftCondition(BaseModel):
    item: ConditionItem
    item_label: str | None = Field(default=None, description="item이 OTHER일 때 조건 이름 (예: 지역 제한)")
    verdict: Literal["ELIGIBLE", "INELIGIBLE", "NEEDS_CHECK"]
    signal_codes: list[str] = Field(default_factory=list, description="자격확인_2026 신호 코드 (예: 가능-2)")
    doc_text: str | None = Field(default=None, description="판정에 쓴 본문 내용 요약 한 줄")
    evidence: DraftEvidence | None = None
    reasoning: str = Field(default="", description="판정 이유 한두 문장")

    @model_validator(mode="before")
    @classmethod
    def _coerce_enums(cls, data):
        if isinstance(data, dict):
            data = dict(data)
            raw = data.get("item")
            if coerce(raw, ConditionItem, None) is None:
                data["item"] = ConditionItem.OTHER
                data["item_label"] = data.get("item_label") or str(raw)
            if data.get("verdict") not in ("ELIGIBLE", "INELIGIBLE", "NEEDS_CHECK"):
                data["verdict"] = "NEEDS_CHECK"
        return data


class EligibilityDraft(BaseModel):
    conditions: list[DraftCondition]
    is_sw_project: bool | None = Field(description="SW 사업 여부 (소프트웨어진흥법 48조 적용 대상인지)")
    sw_basis: str = ""
    requirement_clause_fully_parsed: bool = Field(description="입찰 참가자격 조항 전체를 읽었는지")
    rfp_checked: bool = Field(description="제안요청서의 참가자격·사업 내용까지 확인했는지")
