"""근거 검증 Agent 입력·출력 (LLM이 채우는 Draft 모델)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, field_validator


class VerifyItem(BaseModel):
    key: str
    claim: str
    file_id: str | None = None
    page: int | None = None
    quote: str | None = None
    page_text: str = ""


class VerifyResult(BaseModel):
    key: str
    result: Literal["PASS", "MISMATCH", "INSUFFICIENT"]
    reason: str = ""

    @field_validator("result", mode="before")
    @classmethod
    def _result(cls, v):
        return v if v in ("PASS", "MISMATCH", "INSUFFICIENT") else "INSUFFICIENT"


class VerificationDraft(BaseModel):
    results: list[VerifyResult]


# ---------------------------------------------------------------- 제한 문장 판단 (2026-10-17)


class RestrictionResult(BaseModel):
    """코드가 뽑은 '대기업'·'중소기업' 문장 중 LG CNS의 입찰 참여를 막는 문장이 있는지."""

    item: Literal["LARGE_COMPANY", "SME_COMPETITION"]
    restricted: bool
    sentence_id: str | None = None  # restricted=true면 그 문장 번호 (예: L3)
    reason: str = ""


class RestrictionCheckDraft(BaseModel):
    results: list[RestrictionResult]
