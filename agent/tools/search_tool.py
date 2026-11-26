"""LangChain 문서 검색 도구. 문서는 생성 시 고정되어 Agent가 바꿀 수 없다.

R1 연동 후에는 R1 search_documents를 부르고, 실패하면 이 키워드 검색으로 대체한다(R1 문서 3-12).
"""

from __future__ import annotations

import json

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent.sources.documents import ParsedDocument
from agent.tools.document_search import search_documents
from contracts.schemas import AttachmentKind

NAME = "document_search"
DESCRIPTION = "공고서·제안요청서에서 키워드가 많이 나오는 쪽을 찾아 file_id, 쪽 번호, 본문을 돌려준다."


class DocumentSearchInput(BaseModel):
    query: str = Field(description="찾을 키워드들 (공백으로 구분)")
    # strict 도구라 모델이 항상 채운다(null 가능). CrewAI도 strict 변환 때 기본값을 지운다
    file_kind: str | None = Field(description="NOTICE_DOC(공고서) / RFP(제안요청서) / 생략하면 전체")


def run_search(docs: list[ParsedDocument], query: str, file_kind: str | None = None) -> str:
    kind = AttachmentKind(file_kind) if file_kind in AttachmentKind.__members__ else None
    hits = search_documents(docs, query, kind=kind, top_k=3)
    return json.dumps(hits, ensure_ascii=False) if hits else "검색 결과 없음"


def document_search_tool(docs: list[ParsedDocument]) -> StructuredTool:
    return StructuredTool.from_function(
        lambda query, file_kind=None: run_search(docs, query, file_kind),
        name=NAME, description=DESCRIPTION, args_schema=DocumentSearchInput,
    )
