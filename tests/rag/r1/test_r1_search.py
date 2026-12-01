"""R1 검색 테스트 (qualification_evidence, rfp_context, search_documents). OpenAI 없이 가짜 임베딩(키워드 개수 벡터),
Chroma는 tmp_path(ASCII)에 만든다."""

from types import SimpleNamespace

import pytest

from agent.agents.base import documents_text
from agent.sources.documents import Page, ParsedDocument
from contracts.schemas import AttachmentKind as K, ParseStatus
from rag.common.errors import RetrievalError
from rag.r1 import index as r1_index
from rag.r1 import search as S
from rag.r1.queries import QUALIFICATION_QUERIES

F = {"mode": "OPERATION", "target_posted_at": 20261101}
WORDS = ["자격", "대기업", "중소기업", "업종", "공동수급", "지역", "과업", "인력", "실적", "평가", "보안"]


class FakeEmb:
    """글에 든 키워드 개수로 만든 벡터. 같은 글이면 같은 벡터."""

    def __init__(self, fail=None):
        self.fail, self.calls = fail, 0
        self.embeddings = self

    def create(self, model, input):
        self.calls += 1
        if self.fail:
            raise self.fail
        return SimpleNamespace(data=[SimpleNamespace(embedding=[float(t.count(w)) for w in WORDS] + [0.1]) for t in input])


@pytest.fixture
def emb(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CHROMA_PATH", str(tmp_path / "chroma"))
    monkeypatch.delenv("INCLUDE_RFP_INFO", raising=False)
    e = FakeEmb()
    monkeypatch.setattr(r1_index, "make_embedding_client", lambda: e)
    return e


def doc(fid, text, kind=K.NOTICE_DOC, unit="page", name=None, pages=None):
    return ParsedDocument(file_id=fid, file_name=name or f"{fid}.hwp", kind=kind, parse_status=ParseStatus.SUCCESS,
                          pages=pages or [Page(page=1, text=text)], unit=unit, fmt="hwp")


QUAL = "1. 입찰참가자격\n본 입찰은 대기업 참여를 제한하며 중소기업 자격 업종 등록이 필요하다.\n2. 공동수급\n공동수급은 허용하지 않는다."


def test_qualification_scope_is_notice_and_rfp_only(emb):
    r1_index.index_notice("B1", "000", [doc("f1", QUAL), doc("f2", QUAL, K.RFP), doc("f3", QUAL, K.ETC)])
    rows = S.qualification_evidence("B1", "000", F, embed_client=emb)
    assert rows and {r["file_id"] for r in rows} == {"f1", "f2"}
    assert set(rows[0]) == {"file_id", "file_name", "kind", "page", "text", "section_path", "query_ids"}


def test_etc_is_used_only_when_no_notice_doc(emb):
    r1_index.index_notice("B2", "000", [doc("f2", QUAL, K.RFP), doc("f3", QUAL, K.ETC)])
    assert {r["file_id"] for r in S.qualification_evidence("B2", "000", F, embed_client=emb)} == {"f2", "f3"}


def test_other_notices_and_orders_are_not_mixed(emb):
    r1_index.index_notice("B3", "000", [doc("f1", QUAL)])
    r1_index.index_notice("B3", "001", [doc("f1", QUAL + "\n3. 지역 제한\n지역 제한 없음")])
    r1_index.index_notice("B9", "000", [doc("f1", QUAL)])
    rows = S.qualification_evidence("B3", "000", F, embed_client=emb)
    assert rows and all("지역 제한 없음" not in r["text"] for r in rows)
    # 다른 공고만 있는 범위는 0건
    assert S.qualification_evidence("B4", "000", F, embed_client=emb) == []


def _many_sections(n, prefix):
    return "\n".join(f"{i}. {prefix} {i}\n" + ("입찰참가자격 대기업 중소기업 업종 공동수급 지역 " * (1 + i % 3)) for i in range(1, n + 1))


def test_top5_per_query_merged_without_duplicates_and_query_ids(emb):
    r1_index.index_notice("B5", "000", [doc("f1", _many_sections(20, "조항"))])
    rows = S.qualification_evidence("B5", "000", F, embed_client=emb)
    keys = [(r["file_id"], r["page"], r["text"]) for r in rows]
    assert len(keys) == len(set(keys)) and len(rows) <= 5 * len(QUALIFICATION_QUERIES)
    assert all(r["query_ids"] and set(r["query_ids"]) <= {q["id"] for q in QUALIFICATION_QUERIES} for r in rows)
    per_query = {q["id"]: sum(q["id"] in r["query_ids"] for r in rows) for q in QUALIFICATION_QUERIES}
    assert all(v <= 5 for v in per_query.values()) and max(per_query.values()) == 5
    assert any(len(r["query_ids"]) > 1 for r in rows)  # 여러 질의에 걸린 청크는 하나로 합치고 질의를 모두 적음
    assert rows == sorted(rows, key=lambda r: (r["file_id"], r["page"]))


def test_char_cap_drops_lowest_interleaved_chunks(emb, monkeypatch):
    r1_index.index_notice("B6", "000", [doc("f1", _many_sections(20, "조항"))])
    full = S.qualification_evidence("B6", "000", F, embed_client=emb)
    monkeypatch.setattr(S, "QUALIFICATION_CHAR_CAP", 300)
    capped = S.qualification_evidence("B6", "000", F, embed_client=emb)
    assert 0 < len(capped) < len(full) and sum(len(r["text"]) for r in capped) <= 300
    assert {(r["file_id"], r["page"], r["text"]) for r in capped} <= {(r["file_id"], r["page"], r["text"]) for r in full}


def test_rfp_info_is_excluded_unless_setting_is_on(emb, monkeypatch):
    r1_index.index_notice("B7", "000", [doc("f1", "1. 안내\n해당 없음"), doc("rfp_info", QUAL, K.RFP)])
    assert all(r["file_id"] != "rfp_info" for r in S.qualification_evidence("B7", "000", F, embed_client=emb))
    assert S.search_documents("입찰참가자격", "B7", "000", F, embed_client=emb)[0]["file_id"] == "f1"
    monkeypatch.setenv("INCLUDE_RFP_INFO", "1")
    assert any(r["file_id"] == "rfp_info" for r in S.qualification_evidence("B7", "000", F, embed_client=emb))


def test_rfp_context_returns_documents_text_when_short_without_search(emb, tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CHROMA_PATH", str(tmp_path / "none"))  # 색인을 열지 않는다
    docs = [doc("f2", "과업 범위", K.RFP), doc("f1", "입찰 공고")]
    boom = FakeEmb(fail=AssertionError("임베딩을 부르면 안 됨"))
    assert S.rfp_context("B8", "000", F, docs=docs, embed_client=boom) == documents_text(docs)
    assert boom.calls == 0


def _long_rfp_docs():
    secs = "\n".join(f"{i}. 과업 내용 {i}\n" + ("과업 인력 실적 평가 보안 요구사항을 적는다. " * 20) for i in range(1, 120))
    pages = [Page(page=n, text=secs[(n - 1) * 2700:(n - 1) * 2700 + 3000]) for n in range(1, len(secs) // 2700 + 2)]
    pages = [p for p in pages if p.text]
    return [doc("f10", "", K.RFP, unit="chunk", name="제안요청서.hwp", pages=pages),
            doc("f2", "1. 과업 개요\n" + "과업 평가 " * 50, K.NOTICE_DOC, name="공고서.pdf")]


def test_rfp_context_fills_up_to_40000_chars_when_long(emb):
    docs = _long_rfp_docs()
    assert len(documents_text(docs, limit=10 ** 9)) > 40_000
    r1_index.index_notice("B10", "000", docs)
    text = S.rfp_context("B10", "000", F, docs=docs, embed_client=emb)
    assert 0 < len(text) <= 40_000 and text.startswith("### ")
    blocks = text.split("\n\n### ")
    heads = [b.split("\n", 1)[0] for b in blocks]
    assert all("(file_id=f2, NOTICE_DOC) p." in h or "(file_id=f10, RFP) 구간 " in h for h in heads)  # unit_label은 docs에서
    first_f10 = next(i for i, h in enumerate(heads) if "f10" in h)
    assert all("f2" in h for h in heads[:first_f10])  # f번호 순(f2 → f10)


def test_rfp_context_empty_when_nothing_indexed(emb):
    docs = _long_rfp_docs()
    r1_index.index_notice("B11", "000", [doc("f1", "안내")])  # 컬렉션은 있지만 이 공고 청크는 없음
    assert S.rfp_context("B12", "000", F, docs=docs, embed_client=emb) == ""


def test_search_documents_shape_rank_and_kind(emb):
    r1_index.index_notice("B13", "000", [doc("f1", QUAL), doc("f2", "1. 과업 범위\n과업 내용", K.RFP),
                                         doc("f3", "1. 보안 서약\n보안", K.ETC)])
    hits = S.search_documents("보안", "B13", "000", F, embed_client=emb)
    assert 0 < len(hits) <= 3 and set(hits[0]) == {"file_id", "file_name", "kind", "page", "text"}
    assert hits[0]["file_id"] == "f3"  # 모든 kind(ETC 포함), 하이브리드 순위 그대로
    assert {h["kind"] for h in S.search_documents("보안", "B13", "000", F, kind="RFP", embed_client=emb)} == {"RFP"}
    assert S.search_documents("보안", "B99", "000", F, embed_client=emb) == []


def test_missing_collection_is_config_error(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CHROMA_PATH", str(tmp_path / "empty"))
    with pytest.raises(RetrievalError) as ei:
        S.qualification_evidence("B1", "000", F, embed_client=FakeEmb())
    assert (ei.value.source, ei.value.reason) == ("R1", "config_error")


def _api_error(name, status):
    return type(name, (Exception,), {"status_code": status})(f"{name} {status}")


@pytest.mark.parametrize("err, reason", [(_api_error("RateLimitError", 429), "rate_limit"),
                                         (_api_error("InternalServerError", 503), "server_error"),
                                         (_api_error("AuthenticationError", 401), "config_error")])
def test_embedding_failure_is_retrieval_error(emb, err, reason):
    r1_index.index_notice("B14", "000", [doc("f1", QUAL)])
    for call in (lambda c: S.qualification_evidence("B14", "000", F, embed_client=c),
                 lambda c: S.search_documents("자격", "B14", "000", F, embed_client=c)):
        with pytest.raises(RetrievalError) as ei:
            call(FakeEmb(fail=err))
        assert (ei.value.source, ei.value.reason) == ("R1", reason)


def test_chroma_query_failure_is_retrieval_error(emb, monkeypatch):
    r1_index.index_notice("B15", "000", [doc("f1", QUAL)])

    real = S._collection()

    class Broken:  # get은 되고 query(임베딩 검색)에서 연결이 끊김
        def get(self, **kw):
            return real.get(**kw)

        def query(self, **kw):
            raise type("InternalServerError", (Exception,), {"status_code": 503})("chroma connection lost")
    monkeypatch.setattr(S, "_collection", lambda: Broken())
    with pytest.raises(RetrievalError) as ei:
        S.qualification_evidence("B15", "000", F, embed_client=emb)
    assert (ei.value.source, ei.value.reason, ei.value.retryable) == ("R1", "server_error", True)


def test_invalid_filters_is_invalid_filter(emb):
    with pytest.raises(RetrievalError) as ei:
        S.qualification_evidence("B1", "000", {"mode": "OPERATION"}, embed_client=emb)
    assert ei.value.reason == "invalid_filter"


# ---------------------------------------------------------------- 빈 문자열은 임베딩하지 않음

class RejectsBlank(FakeEmb):
    def create(self, model, input):
        if not input or any(not t.strip() for t in input):
            raise _api_error("BadRequestError", 400)
        return super().create(model, input)


@pytest.mark.parametrize("query", ["", " \n\t　"])
def test_blank_document_search_query_returns_empty_without_embedding(emb, query):
    r1_index.index_notice("B20", "000", [doc("f1", QUAL)])
    e = RejectsBlank()
    assert S.search_documents(query, "B20", "000", F, embed_client=e) == [] and e.calls == 0


def test_blank_queries_are_skipped_and_others_keep_their_own_results(emb, monkeypatch):
    r1_index.index_notice("B21", "000", [doc("f1", QUAL)])
    scope = S._Scope(S._collection(), S._where("B21", "000", None))
    q = {"id": "Q", "text": "대기업 참여 제한", "keywords": "대기업"}
    blank = {"id": "B", "text": "  ", "keywords": "대기업"}
    e = RejectsBlank()
    alone = S._ranks(scope, [q], e)["Q"]
    assert alone and S._ranks(scope, [blank, q], e) == {"B": [], "Q": alone}
    calls = e.calls
    assert S._ranks(scope, [blank], e) == {"B": []} and e.calls == calls  # 모두 비면 부르지 않음
