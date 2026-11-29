"""CrewAI Tool 래퍼. 데이터(문서, 검색 기준일)는 생성 시 고정되어 Agent가 바꿀 수 없다."""

from __future__ import annotations

import json
from datetime import date

from crewai.tools import BaseTool
from pydantic import BaseModel, Field, PrivateAttr

from agent.sources.bid_results import BidResultSource
from agent.sources.documents import ParsedDocument
from agent.tools import search_tool
from agent.tools.search_tool import DocumentSearchInput


class DocumentSearchTool(BaseTool):
    name: str = search_tool.NAME
    description: str = search_tool.DESCRIPTION
    args_schema: type[BaseModel] = DocumentSearchInput
    _docs: list[ParsedDocument] = PrivateAttr(default_factory=list)
    _r1_scope: search_tool.R1Scope | None = PrivateAttr(default=None)

    def __init__(self, docs: list[ParsedDocument], r1_scope: search_tool.R1Scope | None = None, **kw):
        super().__init__(**kw)
        self._docs = docs
        self._r1_scope = r1_scope

    def _run(self, query: str, file_kind: str | None = None) -> str:
        return search_tool.run_search(self._docs, query, file_kind, self._r1_scope)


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
