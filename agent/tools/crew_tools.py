"""CrewAI Tool 래퍼. 데이터(문서, 검색 기준일)는 생성 시 고정되어 Agent가 바꿀 수 없다."""

from __future__ import annotations

import json
from datetime import date

from crewai.tools import BaseTool
from pydantic import BaseModel, Field, PrivateAttr

from contracts.schemas import AttachmentKind
from agent.sources.bid_results import BidResultSource
from agent.sources.documents import ParsedDocument
from agent.tools.document_search import search_documents


class DocumentSearchInput(BaseModel):
    query: str = Field(description="찾을 키워드들 (공백으로 구분)")
    file_kind: str | None = Field(default=None, description="NOTICE_DOC(공고서) / RFP(제안요청서) / 생략하면 전체")


class DocumentSearchTool(BaseTool):
    name: str = "document_search"
    description: str = "공고서·제안요청서에서 키워드가 많이 나오는 쪽을 찾아 file_id, 쪽 번호, 본문을 돌려준다."
    args_schema: type[BaseModel] = DocumentSearchInput
    _docs: list[ParsedDocument] = PrivateAttr(default_factory=list)

    def __init__(self, docs: list[ParsedDocument], **kw):
        super().__init__(**kw)
        self._docs = docs

    def _run(self, query: str, file_kind: str | None = None) -> str:
        kind = AttachmentKind(file_kind) if file_kind in AttachmentKind.__members__ else None
        hits = search_documents(self._docs, query, kind=kind, top_k=3)
        return json.dumps(hits, ensure_ascii=False) if hits else "검색 결과 없음"


class BidResultSearchInput(BaseModel):
    keyword: str | None = Field(default=None, description="공고명에 포함될 키워드")
    org: str | None = Field(default=None, description="수요기관명")


class BidResultSearchTool(BaseTool):
    name: str = "bid_result_search"
    description: str = "대상 공고 게시일 이전의 과거 공고 개찰결과(응찰 업체, 낙찰자)를 검색한다."
    args_schema: type[BaseModel] = BidResultSearchInput
    _source: BidResultSource = PrivateAttr()
    _before: date = PrivateAttr()

    def __init__(self, source: BidResultSource, before: date, **kw):
        super().__init__(**kw)
        self._source = source
        self._before = before  # Agent가 바꿀 수 없음 (누출 방지)

    def _run(self, keyword: str | None = None, org: str | None = None) -> str:
        rows = self._source.search(before=self._before, org=org, keywords=[keyword] if keyword else None)
        return json.dumps([r.model_dump(mode="json") for r in rows[:20]], ensure_ascii=False) or "[]"
