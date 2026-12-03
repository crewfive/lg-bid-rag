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
    assert res == {"indexed": {"f1": 1, "rfp_info": 1}, "skipped": [], "not_indexed": {}, "reindexed": []}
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
    res = r1_index.index_notice("R26BK00000002", "000", [doc("f1"), doc("f2")])
    assert res == {"indexed": {"f2": 1}, "skipped": ["f1"], "not_indexed": {}, "reindexed": []}
    assert len(store.calls) == n_calls + 1  # 내용이 같은 f1은 다시 임베딩하지 않음
    got = collection().get(where={"$and": [{"bid_no": "R26BK00000002"}, {"file_id": "f1"}]}, include=["documents"])
    assert got["documents"] == ["1. 입찰참가자격\n본 입찰은 중소기업자만 참여할 수 있음"]


def test_same_file_id_in_other_order_is_indexed_separately(store):
    r1_index.index_notice("R26BK00000003", "000", [doc("f1")])
    res = r1_index.index_notice("R26BK00000003", "001", [doc("f1")])
    assert res["indexed"] == {"f1": 1}


def test_failed_and_empty_docs_are_not_indexed(store):
    res = r1_index.index_notice("R26BK00000004", "000", [doc("f1", ok=False), doc("f2", text="")])
    assert res == {"indexed": {}, "skipped": [], "not_indexed": {"f1": "다운로드 실패", "f2": "청크 없음"}, "reindexed": []}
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
    assert res == {"indexed": {"f1": 1}, "skipped": [], "not_indexed": {}, "reindexed": []}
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
    assert res == {"indexed": {}, "skipped": [], "not_indexed": {"f1": "청크 없음"}, "reindexed": []} and emb.calls == []


# ---------------------------------------------------------------- 내용이 바뀐 파일은 다시 색인 (content_hash)

OLD, NEW = "1. 옛 조항\n옛 내용만 있는 문장", "1. 새 조항\n새 내용만 있는 문장"


def rows_of(bid, fid="f1"):
    got = collection().get(where={"$and": [{"bid_no": bid}, {"file_id": fid}]}, include=["metadatas", "documents"])
    return got["ids"], got["documents"], [m.get("content_hash") for m in got["metadatas"]]


def rewrite_meta(bid, *drop, **put):
    """예전 코드로 만든 색인처럼 metadata를 바꾼다 (칸을 없애려면 지웠다가 다시 넣어야 한다)."""
    col = collection()
    got = col.get(where={"bid_no": bid}, include=["metadatas", "documents", "embeddings"])
    col.delete(ids=got["ids"])
    col.add(ids=got["ids"], documents=got["documents"], embeddings=got["embeddings"],
            metadatas=[{**{k: v for k, v in m.items() if k not in drop}, **put} for m in got["metadatas"]])


def test_changed_content_replaces_old_chunks(store, caplog):
    long_old = "\n".join(f"{i}. 옛 조항 {i}\n" + "옛 내용만 있는 문장이다. " * 30 for i in range(1, 4))
    r1_index.index_notice("C1", "000", [doc("f1", text=long_old), doc("f2", text=OLD)])
    r1_index.index_notice("C1", "001", [doc("f1", text=OLD)])
    assert len(rows_of("C1")[0]) > 2  # 옛 청크가 새 청크보다 많아도 남지 않아야 한다
    with caplog.at_level("INFO", logger=r1_index.__name__):
        res = r1_index.index_notice("C1", "000", [doc("f1", text=NEW), doc("f2", text=OLD)])
    assert res == {"indexed": {"f1": 1}, "skipped": ["f2"], "not_indexed": {}, "reindexed": ["f1"]}
    got = collection().get(where={"$and": [{"bid_no": "C1"}, {"bid_ord": "000"}, {"file_id": "f1"}]},
                           include=["documents"])
    assert got["documents"] == [NEW]
    other = collection().get(where={"$and": [{"bid_no": "C1"}, {"bid_ord": "001"}]}, include=["documents"])
    assert other["documents"] == [OLD]  # 다른 차수의 같은 file_id는 그대로
    assert any("C1/000 f1" in r.getMessage() and "다시 색인" in r.getMessage()
               for r in caplog.records if r.levelname == "INFO")
    again = r1_index.index_notice("C1", "000", [doc("f1", text=NEW)])
    assert again["skipped"] == ["f1"] and again["reindexed"] == []


def test_unit_boundary_change_is_a_content_change():
    def units(*texts):
        return ParsedDocument(file_id="f1", file_name="a.pdf", kind=AttachmentKind.RFP, fmt="pdf",
                              parse_status=ParseStatus.SUCCESS, pages=[Page(page=n, text=t) for n, t in enumerate(texts, 1)])
    assert r1_index.content_hash(units("가나", "다")) != r1_index.content_hash(units("가", "나다"))
    assert r1_index.content_hash(units("가", "나")) == r1_index.content_hash(units("가", "나"))


def test_old_chunks_without_hash_are_skipped_even_if_content_changed(store):
    r1_index.index_notice("C2", "000", [doc("f1", text=OLD)])
    rewrite_meta("C2", "content_hash", "chunk_total")
    assert rows_of("C2")[2] == [None]
    calls = len(store.calls)
    res = r1_index.index_notice("C2", "000", [doc("f1", text=NEW)])
    assert res == {"indexed": {}, "skipped": ["f1"], "not_indexed": {}, "reindexed": []}
    assert len(store.calls) == calls and rows_of("C2")[1] == [OLD]


def test_embedding_failure_during_reindex_leaves_file_empty_and_next_run_indexes_it(store):
    r1_index.index_notice("C3", "000", [doc("f1", text=OLD)])
    store.fail = _api_error("InternalServerError", 500)
    with pytest.raises(RetrievalError) as ei:
        r1_index.index_notice("C3", "000", [doc("f1", text=NEW)])
    assert ei.value.reason == "server_error" and rows_of("C3")[0] == []  # 옛 청크도 남지 않음
    store.fail = None
    assert r1_index.index_notice("C3", "000", [doc("f1", text=NEW)])["indexed"] == {"f1": 1}
    assert rows_of("C3")[1] == [NEW]


class PartialAdd:
    """넣기가 청크 하나만 넣고 끊기는 컬렉션."""

    def __init__(self, real):
        self.real = real

    def __getattr__(self, name):
        return getattr(self.real, name)

    def add(self, **kw):
        self.real.add(**{k: v[:1] for k, v in kw.items()})
        raise _api_error("InternalServerError", 503)


@pytest.mark.parametrize("already", [True, False])
def test_partial_add_failure_is_cleaned_up_and_next_run_indexes_it(store, monkeypatch, already):
    if already:
        r1_index.index_notice("C4", "000", [doc("f1", text=OLD)])
    real_open = r1_index._open_collection
    with monkeypatch.context() as m:
        m.setattr(r1_index, "_open_collection", lambda: PartialAdd(real_open()))
        with pytest.raises(RetrievalError):
            r1_index.index_notice("C4", "000", [doc("f1", text=THREE)])
    assert rows_of("C4")[0] == []  # 새 해시를 가진 일부 청크가 남으면 다음 실행이 '같음'으로 건너뛴다
    res = r1_index.index_notice("C4", "000", [doc("f1", text=THREE)])
    assert res["indexed"]["f1"] == len(rows_of("C4")[0]) > 1


def test_delete_failure_is_retrieval_error(store, monkeypatch):
    r1_index.index_notice("C5", "000", [doc("f1", text=OLD)])
    calls = len(store.calls)
    real_open = r1_index._open_collection

    class NoDelete(PartialAdd):
        def delete(self, **kw):
            raise _api_error("InternalServerError", 503)
    with monkeypatch.context() as m:
        m.setattr(r1_index, "_open_collection", lambda: NoDelete(real_open()))
        with pytest.raises(RetrievalError) as ei:
            r1_index.index_notice("C5", "000", [doc("f1", text=NEW)])
    assert ei.value.source == "R1" and len(store.calls) == calls  # 지우기가 실패하면 임베딩하지 않음
    assert r1_index.index_notice("C5", "000", [doc("f1", text=NEW)])["reindexed"] == ["f1"]


def test_changed_content_without_chunks_still_removes_old_chunks(store):
    r1_index.index_notice("C6", "000", [doc("f1", text=OLD)])
    res = r1_index.index_notice("C6", "000", [doc("f1", text="")])
    assert res == {"indexed": {}, "skipped": [], "not_indexed": {"f1": "청크 없음"}, "reindexed": []}
    assert rows_of("C6")[0] == []


# ---------------------------------------------------------------- 반쯤 들어간 파일·kind 변경도 다시 색인

def test_chunk_total_is_number_of_stored_chunks_without_blank_ones(store, monkeypatch):
    with monkeypatch.context() as m:
        _with_blank_chunks(m, {2: " "})  # 빈 청크는 저장하지 않으므로 전체 수에도 넣지 않는다
        r1_index.index_notice("D1", "000", [doc("f1", text=THREE)])
        got = collection().get(where={"bid_no": "D1"}, include=["metadatas"])
        assert len(got["ids"]) == 2 and {x["chunk_total"] for x in got["metadatas"]} == {2}
        assert r1_index.index_notice("D1", "000", [doc("f1", text=THREE)])["skipped"] == ["f1"]  # 매번 다시 색인하지 않음


def test_half_indexed_file_is_reindexed(store, caplog):
    r1_index.index_notice("D2", "000", [doc("f1", text=THREE), doc("f2", text=THREE)])
    ids = rows_of("D2")[0]
    assert len(ids) == 3
    collection().delete(ids=ids[1:])  # 넣는 도중 프로그램이 꺼져 일부만 남은 상태 (해시는 같음)
    with caplog.at_level("INFO", logger=r1_index.__name__):
        res = r1_index.index_notice("D2", "000", [doc("f1", text=THREE), doc("f2", text=THREE)])
    assert res == {"indexed": {"f1": 3}, "skipped": ["f2"], "not_indexed": {}, "reindexed": ["f1"]}
    assert sorted(rows_of("D2")[0]) == sorted(ids)
    assert any("D2/000 f1" in r.getMessage() and "1/3" in r.getMessage() for r in caplog.records)
    assert r1_index.index_notice("D2", "000", [doc("f1", text=THREE)])["skipped"] == ["f1"]


def test_partial_chunks_left_by_failed_cleanup_are_reindexed_next_run(store, monkeypatch):
    real_open = r1_index._open_collection

    class NoCleanup(PartialAdd):
        def delete(self, **kw):
            raise _api_error("InternalServerError", 503)
    with monkeypatch.context() as m:
        m.setattr(r1_index, "_open_collection", lambda: NoCleanup(real_open()))
        with pytest.raises(RetrievalError):
            r1_index.index_notice("D3", "000", [doc("f1", text=THREE)])
    assert len(rows_of("D3")[0]) == 1  # 정리까지 실패해 새 해시를 가진 청크 하나가 남음
    res = r1_index.index_notice("D3", "000", [doc("f1", text=THREE)])
    assert res["reindexed"] == ["f1"] and len(rows_of("D3")[0]) == 3


@pytest.mark.parametrize("changed", [{"kind": AttachmentKind.RFP}, {"name": "바뀐 이름.hwp"}])
def test_kind_or_file_name_change_is_reindexed(store, changed):
    r1_index.index_notice("D4", "000", [doc("f1", text=OLD)])
    new = doc("f1", text=OLD, **changed)
    assert r1_index.index_notice("D4", "000", [new])["reindexed"] == ["f1"]
    meta = collection().get(where={"bid_no": "D4"}, include=["metadatas"])["metadatas"]
    assert [(m["kind"], m["file_name"]) for m in meta] == [(new.kind.value, new.file_name)]
    assert r1_index.index_notice("D4", "000", [new])["skipped"] == ["f1"]


def test_old_chunks_without_new_fields_are_skipped(store):
    """content_hash·chunk_total이 없는 옛 색인(chroma_v2 등)은 청크 수나 kind가 달라도 건너뛴다."""
    r1_index.index_notice("D5", "000", [doc("f1", text=THREE)])
    rewrite_meta("D5", "content_hash", "chunk_total")
    collection().delete(ids=rows_of("D5")[0][1:])
    calls = len(store.calls)
    res = r1_index.index_notice("D5", "000", [doc("f1", text=THREE, kind=AttachmentKind.RFP)])
    assert res == {"indexed": {}, "skipped": ["f1"], "not_indexed": {}, "reindexed": []}
    assert len(store.calls) == calls and len(rows_of("D5")[0]) == 1


def test_chunks_with_text_only_hash_and_no_total_behave_as_before(store):
    """b924879 때 만든 색인(본문만의 해시, chunk_total 없음): 본문이 같으면 건너뛰고 다르면 다시 색인한다."""
    import hashlib

    old_hash = hashlib.sha256(OLD.encode("utf-8")).hexdigest()  # 쪽이 하나면 본문 그대로의 sha256
    r1_index.index_notice("D6", "000", [doc("f1", text=OLD)])
    rewrite_meta("D6", "chunk_total", content_hash=old_hash)
    calls = len(store.calls)
    assert r1_index.index_notice("D6", "000", [doc("f1", text=OLD)])["skipped"] == ["f1"]
    assert len(store.calls) == calls
    assert r1_index.index_notice("D6", "000", [doc("f1", text=NEW)])["reindexed"] == ["f1"]
    assert rows_of("D6")[1] == [NEW]


def test_result_counts_are_logged_once_per_call(store, caplog):
    """색인 결과 숫자는 State(r1_index)에 칸을 늘리지 않고 로그로만 남긴다."""
    def summary():
        out = [r.getMessage() for r in caplog.records if r.levelname == "INFO" and "R1 색인 결과" in r.getMessage()]
        caplog.clear()
        return out
    r1_index.index_notice("D7", "000", [doc("f1", text=THREE), doc("f2", text=OLD)])
    with caplog.at_level("INFO", logger=r1_index.__name__):
        caplog.clear()
        docs = [doc("f1", text=THREE), doc("f2", text=NEW), doc("f3", text=THREE), doc("f4", ok=False)]
        r1_index.index_notice("D7", "000", docs)
        assert summary() == ["R1 색인 결과 D7/000: 색인 2개(청크 4개, 그중 다시 색인 1개), 건너뜀 1개, 색인 안 함 1개"]
        r1_index.index_notice("D7", "000", docs[:3])  # 모두 건너뛰어도 남긴다
        assert summary() == ["R1 색인 결과 D7/000: 색인 0개(청크 0개, 그중 다시 색인 0개), 건너뜀 3개, 색인 안 함 0개"]
        store.fail = _api_error("InternalServerError", 500)
        with pytest.raises(RetrievalError):  # 실패는 예외(r1_index의 error)로 알린다
            r1_index.index_notice("D7", "001", [doc("f1", text=THREE)])
        assert summary() == []
