"""Agent 출력 모델이 공유하는 근거(DraftEvidence)와 enum 보정 함수.

LLM은 판정·인용·쪽수만 채운다. verified, label 같은 값은 코드(flow/guards, flow/assemble)가 채운다.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from contracts.schemas import EvidenceSource


def coerce(value, enum, default):
    """LLM이 enum 밖의 값을 내도 분석 전체가 실패하지 않도록 안전한 기본값으로 바꾼다."""
    try:
        return enum(value)
    except ValueError:
        return default


class DraftEvidence(BaseModel):
    source: EvidenceSource | None = Field(description="NOTICE_DOC(공고서) / RFP(제안요청서) / SCREEN(화면값) / FILE_NAME(첨부 파일명)")
    file_id: str | None = Field(default=None, description="첨부 file_id (문서 근거일 때 필수)")
    page: int | None = Field(default=None, description="쪽 번호 (문서 근거일 때 필수)")
    quote: str | None = Field(default=None, description="원문을 그대로 옮긴 문장. 요약·의역 금지")

    @field_validator("source", mode="before")
    @classmethod
    def _source(cls, v):
        return coerce(v, EvidenceSource, None)  # 모르는 출처 → 근거 없음 취급
