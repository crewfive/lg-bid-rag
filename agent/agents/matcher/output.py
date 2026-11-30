"""유사 공고 매칭 Agent 출력 (LLM이 채우는 Draft 모델)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class MatchItem(BaseModel):
    bid_no: str
    why_similar: str


class MatchDraft(BaseModel):
    similar: list[MatchItem] = Field(default_factory=list)
    predecessor: MatchItem | None = Field(default=None, description="같은 기관의 직전 사업 공고")
