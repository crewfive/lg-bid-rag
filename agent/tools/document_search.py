"""문서 검색: 공고서·제안요청서에서 해당 부분과 쪽수를 찾는다. POC는 키워드 점수 방식."""

from __future__ import annotations

from contracts.schemas import AttachmentKind
from agent.sources.documents import ParsedDocument
from agent.tools.quote_check import normalize

QUALIFICATION_KEYWORDS = [
    "입찰참가자격", "참가자격", "대기업", "상호출자", "중소기업", "중기간", "제48조",
    "업종", "공동수급", "공동이행", "참여할 수 없", "참여가 가능",
]


def search_documents(
    docs: list[ParsedDocument],
    query: str,
    kind: AttachmentKind | None = None,
    top_k: int = 3,
) -> list[dict]:
    terms = [normalize(t) for t in query.split() if normalize(t)]
    scored = []
    for d in docs:
        if not d.ok or (kind and d.kind is not kind):
            continue
        for p in d.pages:
            text = normalize(p.text)
            score = sum(text.count(t) for t in terms)
            if score:
                scored.append((score, d, p))
    scored.sort(key=lambda x: -x[0])
    return [
        {"file_id": d.file_id, "file_name": d.file_name, "kind": d.kind.value, "page": p.page, "text": p.text}
        for _, d, p in scored[:top_k]
    ]


def find_qualification_pages(docs: list[ParsedDocument], limit: int = 8) -> list[dict]:
    """공고서·제안요청서에서 입찰 참가자격과 관련된 쪽을 모두 뽑는다 (자격 판정 Agent 입력)."""
    hits = []
    for d in docs:
        if not d.ok or d.kind is AttachmentKind.ETC:
            continue
        for p in d.pages:
            text = normalize(p.text)
            score = sum(text.count(normalize(k)) for k in QUALIFICATION_KEYWORDS)
            if score:
                hits.append((score, d, p))
    hits.sort(key=lambda x: -x[0])
    picked = sorted(hits[:limit], key=lambda x: (x[1].file_id, x[2].page))
    return [
        {"file_id": d.file_id, "file_name": d.file_name, "kind": d.kind.value, "page": p.page, "text": p.text}
        for _, d, p in picked
    ]
