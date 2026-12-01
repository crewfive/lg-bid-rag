"""LangChain 문서 검색 도구. 문서는 생성 시 고정되어 Agent가 바꿀 수 없다.

r1_scope(bid_no, bid_ord, filters, file_ids)가 있으면 R1 하이브리드 검색(rag.r1.search_documents)을 쓰고, R1이 RetrievalError를
내거나 0건을 주면 재시도 없이 바로 원본 키워드 검색으로 대체한다(도구 호출은 Agent 안에서 일어나 노드가 끼어들 수 없다. R1 문서 3-12).
r1_scope가 없으면 원본 키워드 검색 그대로다. r1_scope는 runner가 request로 만들고, 설정 R1_TOOL_SEARCH가 꺼져 있으면 None이다.
R1 검색 범위는 도구가 받은 docs로 제한한다. file_ids는 run_search가 docs에서 만든다(색인에 남은 다른 파일은 보지 않음).
"""

from __future__ import annotations

import json
import logging
from typing import NamedTuple

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent.sources.documents import ParsedDocument
from agent.tools.document_search import search_documents
from contracts.schemas import AnalyzeRequest, AttachmentKind

log = logging.getLogger(__name__)

NAME = "document_search"
DESCRIPTION = "공고서·제안요청서에서 키워드가 많이 나오는 쪽을 찾아 file_id, 쪽 번호, 본문을 돌려준다."


class DocumentSearchInput(BaseModel):
    query: str = Field(description="찾을 키워드들 (공백으로 구분)")
    # strict 도구라 모델이 항상 채운다(null 가능). CrewAI도 strict 변환 때 기본값을 지운다
    file_kind: str | None = Field(description="NOTICE_DOC(공고서) / RFP(제안요청서) / 생략하면 전체")


class R1Scope(NamedTuple):
    """R1 검색 범위. filters는 R1 공통 키(mode, target_posted_at). target_business_group_id는 request에 없어 넣지 않는다."""
    bid_no: str
    bid_ord: str
    filters: dict
    file_ids: list[str] | None = None  # run_search가 항상 docs의 ok 문서로 채운다


def r1_scope_for(request: AnalyzeRequest) -> R1Scope | None:
    """설정 R1_TOOL_SEARCH가 켜져 있을 때만 request에서 R1 검색 범위를 만든다. 꺼져 있으면 None(원본 검색)."""
    from agent.config import get_settings

    if not get_settings().r1_tool_search:
        return None
    n = request.notice
    filters = {"mode": request.mode.value, "target_posted_at": int(n.posted_at.strftime("%Y%m%d"))}
    return R1Scope(n.bid_no, n.bid_ord, filters)


def run_search(docs: list[ParsedDocument], query: str, file_kind: str | None = None,
               r1_scope: R1Scope | None = None) -> str:
    kind = AttachmentKind(file_kind) if file_kind in AttachmentKind.__members__ else None
    hits = None
    if r1_scope is not None:
        r1_scope = r1_scope._replace(file_ids=[d.file_id for d in docs if d.ok])
        from rag.common.errors import RetrievalError
        from rag.r1 import search_documents as r1_search_documents

        try:
            hits = r1_search_documents(query, r1_scope.bid_no, r1_scope.bid_ord, r1_scope.filters, top_k=3,
                                       kind=kind.value if kind else None, file_ids=r1_scope.file_ids)
        except RetrievalError as e:
            log.warning("[%s/%s] R1 검색 실패, 기존 방식 사용 (문서 검색 도구): %s", r1_scope.bid_no, r1_scope.bid_ord,
                        e.to_state())
            hits = None
        else:
            if not hits:  # 색인되지 않은 공고는 R1이 오류 대신 0건을 준다. Agent가 '검색 결과 없음'만 받지 않게 원본으로
                log.warning("[%s/%s] R1 검색 실패, 기존 방식 사용 (문서 검색 도구): R1 0건", r1_scope.bid_no, r1_scope.bid_ord)
                hits = None
    if hits is None:
        hits = search_documents(docs, query, kind=kind, top_k=3)
    return json.dumps(hits, ensure_ascii=False) if hits else "검색 결과 없음"


def document_search_tool(docs: list[ParsedDocument], r1_scope: R1Scope | None = None) -> StructuredTool:
    return StructuredTool.from_function(
        lambda query, file_kind=None: run_search(docs, query, file_kind, r1_scope),
        name=NAME, description=DESCRIPTION, args_schema=DocumentSearchInput,
    )
