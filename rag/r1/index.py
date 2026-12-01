"""R1 색인: 분석 대상 공고의 첨부 문서를 조항 단위로 잘라 Chroma에 넣는다 (그래프 연동 계약 3-12).

- 컬렉션은 하나(`r1_chunks`)만 쓰고 계속 쌓는다. 저장 위치는 rag.common.config.chroma_path("R1")(RAG_CHROMA_PATH).
- (bid_no, bid_ord, file_id)가 이미 있으면 내용 해시(metadata content_hash)를 비교한다. 같으면 건너뛰고, 다르면 옛 청크를
  지우고 다시 색인한다(예: 다른 이전 공고로 바뀐 prev_rfp, 다시 받아 번호가 밀린 rfp_info).
  예외: 해시가 없는 옛 색인(content_hash를 넣기 전에 만든 청크)은 내용이 바뀌었어도 건너뛴다.
  비교할 값이 없고, '다름'으로 보면 평가 색인(chroma_v2)까지 모두 다시 임베딩하게 되기 때문이다.
- 임베딩은 index_text(조항 제목 접두어 포함), 저장 문서(documents)는 원문 text.
- BM25는 검색할 때 필터를 통과한 청크로 만든다. 색인에서는 metadata `index_text`만 저장한다.
- R1은 누출 필터(known_at, business_group_id)를 쓰지 않는다. 범위는 bid_no·bid_ord·kind로 건다.
- index_text가 비었거나 공백뿐인 청크는 임베딩하지 않고 그 청크만 뺀다(WARNING). OpenAI는 빈 입력에 400을 낸다.
- 이 함수 안에서는 재시도하지 않는다. 실패는 RetrievalError(source="R1")로 올린다.
"""

from __future__ import annotations

import hashlib
import logging

from rag.common.config import EMBEDDING_MODEL, chroma_path, make_embedding_client
from rag.common.errors import RetrievalError, from_exception

from .chunker import chunk_document

log = logging.getLogger(__name__)

SOURCE = "R1"
COLLECTION = "r1_chunks"
EMBED_BATCH = 100
METADATA_KEYS = ("bid_no", "bid_ord", "file_id", "kind", "page_start", "page_end",
                 "section_path", "is_table", "text_type", "file_name", "index_text", "content_hash")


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


def content_hash(doc) -> str:
    """문서 내용 해시: 단위(쪽·구간)별 텍스트를 순서대로 이어 붙인 sha256.
    단위 사이에 NUL을 넣어, 글자가 같아도 쪽이 달라지면(근거 page가 달라짐) 다른 내용으로 본다."""
    return hashlib.sha256("\0".join(p.text for p in doc.pages).encode("utf-8", "surrogatepass")).hexdigest()


def _file_where(bid_no: str, bid_ord: str, file_id: str) -> dict:
    return {"$and": [{"bid_no": bid_no}, {"bid_ord": bid_ord}, {"file_id": file_id}]}


def _indexed_hashes(col, where: dict) -> set[str | None]:
    """이미 색인된 그 파일 청크들의 content_hash. 색인이 없으면 빈 집합, 해시가 없는 옛 청크는 None."""
    try:
        got = col.get(where=where, include=["metadatas"])
    except Exception as e:  # noqa: BLE001
        raise from_exception(e, SOURCE) from e
    return {m.get("content_hash") for m in got["metadatas"]}


def index_notice(bid_no: str, bid_ord: str, docs) -> dict:
    """공고 한 차수의 문서(ParsedDocument 목록)를 색인한다.

    반환: {"indexed": {file_id: 청크 수}, "skipped": [이미 있던 file_id], "not_indexed": {file_id: 이유},
           "reindexed": [내용이 바뀌어 다시 색인한 file_id]} (reindexed의 청크 수는 indexed에도 들어 있다)
    - 읽기 실패(FAILED) 문서와 청크가 0개인 문서(빈 청크를 빼고 남은 것이 없는 문서 포함)는 not_indexed.
    - 다시 색인은 지우기 → 임베딩 → 넣기 순서다. 옛 내용이 검색에 남지 않게 먼저 지운다. 도중에 실패하면 그 file_id는
      비어 있고, 다음 실행에서 새 파일처럼 색인된다(그때는 reindexed가 아니라 indexed에만 들어간다).
    - 새 내용에서 청크가 하나도 안 나와도 옛 청크는 지운다(not_indexed).
    - 실패하면 RetrievalError(source="R1"). 그 전에 끝난 file_id는 색인된 채로 남는다(파일 단위로 한 번에 넣는다).
    """
    col = _open_collection()
    result: dict = {"indexed": {}, "skipped": [], "not_indexed": {}, "reindexed": []}
    client = None
    for doc in docs:
        fid = doc.file_id
        if not doc.ok:
            result["not_indexed"][fid] = doc.fail_reason or "문서를 읽지 못함"
            continue
        where, digest = _file_where(bid_no, bid_ord, fid), content_hash(doc)
        hashes = _indexed_hashes(col, where)
        # {None}: 해시가 없는 옛 색인은 비교할 수 없어 '다름'으로 보지 않는다(모듈 설명의 예외)
        if hashes in ({digest}, {None}):
            result["skipped"].append(fid)
            continue
        changed = bool(hashes)
        if changed:
            log.info("R1 색인 %s/%s %s: 내용이 바뀌어 옛 청크를 지우고 다시 색인", bid_no, bid_ord, fid)
            try:
                col.delete(where=where)
            except Exception as e:  # noqa: BLE001
                raise from_exception(e, SOURCE) from e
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
        metadatas = [{**c.metadata, "file_name": doc.file_name, "index_text": c.index_text, "content_hash": digest}
                     for c in chunks]
        try:
            col.add(ids=[c.id for c in chunks], embeddings=embeddings,
                    documents=[c.text for c in chunks], metadatas=metadatas)
        except Exception as e:  # noqa: BLE001
            # 일부만 들어갔으면 새 해시 때문에 다음 실행이 '같음'으로 보고 건너뛴다 → 그 파일을 비워 둔다
            try:
                col.delete(where=where)
            except Exception:  # noqa: BLE001
                log.error("R1 색인 %s/%s %s: 넣기 실패 뒤 정리도 실패, 일부 청크가 남았을 수 있음", bid_no, bid_ord, fid)
            raise from_exception(e, SOURCE) from e
        result["indexed"][fid] = len(chunks)
        if changed:
            result["reindexed"].append(fid)
        log.info("R1 색인 %s/%s %s: 청크 %d개", bid_no, bid_ord, fid, len(chunks))
    return result
