"""R1 index_notice 테스트. OpenAI는 부르지 않는다(가짜 임베딩 클라이언트). Chroma는 tmp_path(ASCII)에 만든다."""

from dataclasses import replace
from types import SimpleNamespace

import openai
import pytest

from agent.sources.documents import Page, ParsedDocument
from contracts.schemas import AttachmentKind, ParseStatus
from rag.common.errors import RetrievalError
from rag.r1 import index as r1_index


class FakeEmbeddings:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def create(self, model, input):
        if self.fail:
            raise self.fail
        self.calls.append((model, list(input)))
        return SimpleNamespace(data=[SimpleNamespace(embedding=[float(len(t) % 7), 1.0, 0.5]) for t in input])


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "chroma"
    assert str(path).isascii()
    monkeypatch.setenv("RAG_CHROMA_PATH", str(path))
    emb = FakeEmbeddings()
    monkeypatch.setattr(r1_index, "make_embedding_client", lambda: SimpleNamespace(embeddings=emb))
    return emb


def doc(fid, text="1. 입찰참가자격\n본 입찰은 중소기업자만 참여할 수 있음", kind=AttachmentKind.NOTICE_DOC, ok=True,
        name=None):
    return ParsedDocument(file_id=fid, file_name=name or f"{fid}_공고문.hwp", kind=kind,
                          parse_status=ParseStatus.SUCCESS if ok else ParseStatus.FAILED,
                          pages=[Page(page=1, text=text)] if ok else [], fail_reason=None if ok else "다운로드 실패",
                          fmt="hwp")


def collection():
    return r1_index._open_collection()


def test_index_stores_metadata_text_and_index_text(store):
    res = r1_index.index_notice("R26BK00000001", "000", [doc("f1"), doc("rfp_info", kind=AttachmentKind.RFP,
                                                                         name="제안요청서(추가).hwp")])
    assert res == {"indexed": {"f1": 1, "rfp_info": 1}, "skipped": [], "not_indexed": {}}
    got = collection().get(where={"bid_no": "R26BK00000001"}, include=["metadatas", "documents"])
    by_id = dict(zip(got["ids"], zip(got["metadatas"], got["documents"])))
    meta, text = by_id["R26BK00000001:000:f1:1"]
    assert set(meta) == set(r1_index.METADATA_KEYS)
    assert meta["kind"] == "NOTICE_DOC" and meta["page_start"] == 1 and meta["page_end"] == 1
    assert meta["is_table"] is False and meta["text_type"] == "source" and meta["file_name"] == "f1_공고문.hwp"
    assert text == "1. 입찰참가자격\n본 입찰은 중소기업자만 참여할 수 있음"  # documents = 원문
    assert meta["index_text"] == "1. 입찰참가자격\n본 입찰은 중소기업자만 참여할 수 있음"
    assert by_id["R26BK00000001:000:rfp_info:1"][0]["kind"] == "RFP"  # rfp_info도 kind·file_id 그대로
    assert store.calls[0][0] == "text-embedding-3-small"


def test_reindex_skips_existing_file_ids_and_adds_only_new(store):
    r1_index.index_notice("R26BK00000002", "000", [doc("f1")])
    n_calls = len(store.calls)
    res = r1_index.index_notice("R26BK00000002", "000", [doc("f1", text="1. 바뀐 내용\n다른 문장"), doc("f2")])
    assert res == {"indexed": {"f2": 1}, "skipped": ["f1"], "not_indexed": {}}
    assert len(store.calls) == n_calls + 1  # f1은 다시 임베딩하지 않음
    got = collection().get(where={"$and": [{"bid_no": "R26BK00000002"}, {"file_id": "f1"}]}, include=["documents"])
    assert got["documents"] == ["1. 입찰참가자격\n본 입찰은 중소기업자만 참여할 수 있음"]  # 내용이 바뀌어도 그대로


def test_same_file_id_in_other_order_is_indexed_separately(store):
    r1_index.index_notice("R26BK00000003", "000", [doc("f1")])
    res = r1_index.index_notice("R26BK00000003", "001", [doc("f1")])
    assert res["indexed"] == {"f1": 1}


def test_failed_and_empty_docs_are_not_indexed(store):
    res = r1_index.index_notice("R26BK00000004", "000", [doc("f1", ok=False), doc("f2", text="")])
    assert res == {"indexed": {}, "skipped": [], "not_indexed": {"f1": "다운로드 실패", "f2": "청크 없음"}}
    assert store.calls == []


def test_non_ascii_chroma_path_is_config_error(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CHROMA_PATH", str(tmp_path / "한글경로" / "chroma"))
    with pytest.raises(RetrievalError) as ei:
        r1_index.index_notice("R26BK00000005", "000", [doc("f1")])
    assert ei.value.source == "R1" and ei.value.reason == "config_error" and ei.value.retryable is False


def _api_error(name, status):
    return type(name, (Exception,), {"status_code": status})(f"{name} {status}")


@pytest.mark.parametrize("err, reason, retryable", [
    (_api_error("RateLimitError", 429), "rate_limit", True),
    (_api_error("InternalServerError", 500), "server_error", True),
    (_api_error("AuthenticationError", 401), "config_error", False),
])
def test_embedding_failure_is_retrieval_error(store, err, reason, retryable):
    store.fail = err
    with pytest.raises(RetrievalError) as ei:
        r1_index.index_notice("R26BK00000006", "000", [doc("f1")])
    assert (ei.value.source, ei.value.reason, ei.value.retryable) == ("R1", reason, retryable)
    assert collection().get(where={"bid_no": "R26BK00000006"})["ids"] == []  # 실패한 파일은 넣지 않음


def test_missing_api_key_is_config_error(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CHROMA_PATH", str(tmp_path / "chroma"))

    def no_key():
        raise openai.OpenAIError("The api_key client option must be set")
    monkeypatch.setattr(r1_index, "make_embedding_client", no_key)
    with pytest.raises(RetrievalError) as ei:
        r1_index.index_notice("R26BK00000007", "000", [doc("f1")])
    assert ei.value.reason == "config_error"


# ---------------------------------------------------------------- 빈 문자열은 임베딩하지 않음

class RejectsBlank(FakeEmbeddings):
    """실제 API처럼 빈 입력(빈 목록 포함)이면 400을 낸다."""

    def create(self, model, input):
        if not input or any(not t.strip() for t in input):
            raise _api_error("BadRequestError", 400)
        return super().create(model, input)


def _with_blank_chunks(monkeypatch, blanks):
    """chunk_document 결과에서 blanks 번호(1부터)의 index_text를 공백류로 바꾼다."""
    real = r1_index.chunk_document

    def fake(d, **kw):
        chunks = real(d, **kw)
        return [replace(c, index_text=blanks[n]) if n in blanks else c for n, c in enumerate(chunks, 1)]
    monkeypatch.setattr(r1_index, "chunk_document", fake)


THREE = "\n".join(f"{i}. 조항 {i}\n" + "입찰참가자격 내용을 적는다. " * 30 for i in range(1, 4))


def test_blank_chunks_are_skipped_and_the_rest_is_indexed(store, monkeypatch, caplog):
    emb = RejectsBlank()
    monkeypatch.setattr(r1_index, "make_embedding_client", lambda: SimpleNamespace(embeddings=emb))
    _with_blank_chunks(monkeypatch, {1: "", 3: " \n\t　"})
    with caplog.at_level("WARNING", logger=r1_index.__name__):
        res = r1_index.index_notice("R26BK00000008", "000", [doc("f1", text=THREE)])
    assert res == {"indexed": {"f1": 1}, "skipped": [], "not_indexed": {}}
    got = collection().get(where={"bid_no": "R26BK00000008"}, include=["metadatas", "documents"])
    assert got["ids"] == ["R26BK00000008:000:f1:2"]  # 남은 청크의 번호는 그대로
    assert "조항 2" in got["metadatas"][0]["index_text"] and "조항 2" in got["documents"][0]  # 글·metadata가 밀리지 않음
    assert [len(texts) for _, texts in emb.calls] == [1]
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warned) == 2 and all("R26BK00000008" in m and "f1" in m for m in warned)
    assert "R26BK00000008:000:f1:1" in warned[0] and "R26BK00000008:000:f1:3" in warned[1]


def test_document_with_only_blank_chunks_does_not_call_embedding(store, monkeypatch):
    emb = RejectsBlank()
    monkeypatch.setattr(r1_index, "make_embedding_client", lambda: SimpleNamespace(embeddings=emb))
    _with_blank_chunks(monkeypatch, {1: " ", 2: "", 3: "\n"})
    res = r1_index.index_notice("R26BK00000009", "000", [doc("f1", text=THREE)])
    assert res == {"indexed": {}, "skipped": [], "not_indexed": {"f1": "청크 없음"}} and emb.calls == []
