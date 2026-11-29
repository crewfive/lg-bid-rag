"""첨부 문서 모델과 공급자 인터페이스. 실제 다운로드·파싱은 서버(app/services/agent_sources.py)가 구현한다."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, Field

from contracts.schemas import Attachment, AttachmentKind, AttachmentResult, ParseStatus


class Page(BaseModel):
    page: int
    text: str


class ParsedDocument(BaseModel):
    file_id: str
    file_name: str
    kind: AttachmentKind
    parse_status: ParseStatus
    pages: list[Page] = Field(default_factory=list)
    fail_reason: str | None = None
    # page: 실제 쪽 번호 / chunk: 쪽 경계를 모르는 HWP를 일정 길이로 자른 구간 번호
    unit: Literal["page", "chunk"] = "page"
    # 첫 바이트로 판별한 실제 형식(pdf/hwp/hwpx). 확장자와 다를 수 있다. 모르면 None (2026-11-29, R1 청크의 PDF 줄 잇기용)
    fmt: str | None = None

    @property
    def ok(self) -> bool:
        return self.parse_status is ParseStatus.SUCCESS

    def page_text(self, page: int) -> str | None:
        for p in self.pages:
            if p.page == page:
                return p.text
        return None

    def unit_label(self, number: int) -> str:
        return f"p.{number}" if self.unit == "page" else f"구간 {number}"

    def to_result(self, url: str | None = None) -> AttachmentResult:
        return AttachmentResult(
            file_id=self.file_id,
            file_name=self.file_name,
            url=url,
            kind=self.kind,
            parse_status=self.parse_status,
            page_count=len(self.pages) if self.ok else None,
            fail_reason=self.fail_reason,
        )


def classify_kind(file_name: str) -> AttachmentKind:
    if any(k in file_name for k in ("제안요청서", "RFP", "과업지시서", "과업내용서")):
        return AttachmentKind.RFP
    # '1. 입찰공고(제2026-24호).pdf', '재공고_….hwp', '공고(STEP …).hwp' 같은 이름. '정정공고'는 키워드로 넣지 않는다
    if any(k in file_name for k in ("공고서", "공고문", "입찰공고", "재공고", "공고(")):
        return AttachmentKind.NOTICE_DOC
    return AttachmentKind.ETC


class DocumentSource(Protocol):
    def fetch(self, attachment: Attachment) -> ParsedDocument:
        """실패해도 예외 대신 parse_status=FAILED를 돌려준다."""
