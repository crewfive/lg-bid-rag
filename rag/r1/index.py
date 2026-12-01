"""R1 색인: 분석 대상 공고의 첨부 문서를 조항 단위로 잘라 Chroma에 넣는다 (그래프 연동 계약 3-12).

- 컬렉션은 하나(`r1_chunks`)만 쓰고 계속 쌓는다. 저장 위치는 rag.common.config.chroma_path("R1")(RAG_CHROMA_PATH).
- (bid_no, bid_ord, file_id)가 이미 있으면 다시 임베딩하지 않고 건너뛴다(내용이 바뀌었어도). 새 file_id만 더한다.
- 임베딩은 index_text(조항 제목 접두어 포함), 저장 문서(documents)는 원문 text.
- BM25는 검색할 때 필터를 통과한 청크로 만든다. 색인에서는 metadata `index_text`만 저장한다.
- R1은 누출 필터(known_at, business_group_id)를 쓰지 않는다. 범위는 bid_no·bid_ord·kind로 건다.
- index_text가 비었거나 공백뿐인 청크는 임베딩하지 않고 그 청크만 뺀다(WARNING). OpenAI는 빈 입력에 400을 낸다.
- 이 함수 안에서는 재시도하지 않는다. 실패는 RetrievalError(source="R1")로 올린다.
"""

from __future__ import annotations

import logging

from rag.common.config import EMBEDDING_MODEL, chroma_path, make_embedding_client
from rag.common.errors import RetrievalError, from_exception

from .chunker import chunk_document

log = logging.getLogger(__name__)

SOURCE = "R1"
COLLECTION = "r1_chunks"
EMBED_BATCH = 100
METADATA_KEYS = ("bid_no", "bid_ord", "file_id", "kind", "page_start", "page_end",
                 "section_path", "is_table", "text_type", "file_name", "index_text")


def _open_collection():
    """Chroma 컬렉션. 경로가 ASCII가 아니면 chroma_path가 config_error를 낸다."""
    path = chroma_path(SOURCE)
    try:
        import chromadb

        client = chromadb.PersistentClient(path=str(path))
        return client.get_or_create_collection(COLLECTION, embedding_function=None, metadata={"hnsw:space": "cosine"})
    except RetrievalError:
        raise
    except Exception as e:  # noqa: BLE001
        raise from_exception(e, SOURCE) from e


def _embedding_client():
    try:
        return make_embedding_client()
    except Exception as e:  # noqa: BLE001  키 없음·openai 없음 → config_error
        raise from_exception(e, SOURCE) from e


def _embed(client, texts: list[str]) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), EMBED_BATCH):
        try:
            r = client.embeddings.create(model=EMBEDDING_MODEL, input=texts[i:i + EMBED_BATCH])
        except Exception as e:  # noqa: BLE001  429→rate_limit, 5xx→server_error, 401·403→config_error …
            raise from_exception(e, SOURCE) from e
        out += [x.embedding for x in r.data]
    return out


def _already_indexed(col, bid_no: str, bid_ord: str, file_id: str) -> bool:
    try:
        got = col.get(where={"$and": [{"bid_no": bid_no}, {"bid_ord": bid_ord}, {"file_id": file_id}]},
                      limit=1, include=[])
    except Exception as e:  # noqa: BLE001
        raise from_exception(e, SOURCE) from e
    return bool(got["ids"])


def index_notice(bid_no: str, bid_ord: str, docs) -> dict:
    """공고 한 차수의 문서(ParsedDocument 목록)를 색인한다.

    반환: {"indexed": {file_id: 청크 수}, "skipped": [이미 있던 file_id], "not_indexed": {file_id: 이유}}
    - 읽기 실패(FAILED) 문서와 청크가 0개인 문서(빈 청크를 빼고 남은 것이 없는 문서 포함)는 not_indexed.
    - 실패하면 RetrievalError(source="R1"). 그 전에 끝난 file_id는 색인된 채로 남는다(파일 단위로 한 번에 넣는다).
    """
    col = _open_collection()
    result: dict = {"indexed": {}, "skipped": [], "not_indexed": {}}
    client = None
    for doc in docs:
        fid = doc.file_id
        if not doc.ok:
            result["not_indexed"][fid] = doc.fail_reason or "문서를 읽지 못함"
            continue
        if _already_indexed(col, bid_no, bid_ord, fid):
            result["skipped"].append(fid)
            continue
        chunks = []
        for c in chunk_document(doc, bid_no=bid_no, bid_ord=bid_ord):
            if c.index_text.strip():
                chunks.append(c)
            else:  # 청크 번호는 c.id의 마지막 칸. 남은 청크의 번호는 바꾸지 않는다
                log.warning("R1 색인 %s/%s %s: 빈 청크 건너뜀 (청크 %s, %s)", bid_no, bid_ord, fid, c.id.rsplit(":", 1)[-1], c.id)
        if not chunks:
            result["not_indexed"][fid] = "청크 없음"
            continue
        if client is None:
            client = _embedding_client()
        embeddings = _embed(client, [c.index_text for c in chunks])
        metadatas = [{**c.metadata, "file_name": doc.file_name, "index_text": c.index_text} for c in chunks]
        try:
            col.add(ids=[c.id for c in chunks], embeddings=embeddings,
                    documents=[c.text for c in chunks], metadatas=metadatas)
        except Exception as e:  # noqa: BLE001
            raise from_exception(e, SOURCE) from e
        result["indexed"][fid] = len(chunks)
        log.info("R1 색인 %s/%s %s: 청크 %d개", bid_no, bid_ord, fid, len(chunks))
    return result
