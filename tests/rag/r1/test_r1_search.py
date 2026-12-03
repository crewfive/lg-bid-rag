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


# ---------------------------------------------------------------- 검색 범위 = 넘겨받은 문서 (색인에 남은 다른 파일은 보지 않음)

EVAL = {"mode": "EVALUATION", "target_posted_at": 20261001}
LATE = ("1. 입찰참가자격\n나중에 등록된 문서: 대기업 중소기업 자격 업종 공동수급 지역 과업 인력 실적 평가 보안\n"
        "2. 평가기준\n" + "평가 " * 120)


def _failed(fid):
    return ParsedDocument(file_id=fid, file_name=f"{fid}.hwp", kind=K.RFP, parse_status=ParseStatus.FAILED,
                          pages=[], fail_reason="다운로드 실패", fmt="hwp")


def _tool(docs, query, bid, filters, emb, monkeypatch):
    """Agent 문서 검색 도구(두 runner 공통 run_search)가 실제 R1 검색을 쓰게 한다."""
    import json

    from agent.tools import search_tool

    monkeypatch.setattr(S, "make_embedding_client", lambda: emb)
    out = search_tool.run_search(docs, query, None, search_tool.R1Scope(bid, "000", filters))
    return [] if out == "검색 결과 없음" else json.loads(out)


@pytest.mark.parametrize("stale", ["rfp_info", "rfp_info_2", "prev_rfp"])
def test_stale_indexed_files_are_not_searched_when_not_in_docs(emb, monkeypatch, stale):
    """운영 모드에서 먼저 색인된 rfp_info(이후 등록)나 옛 prev_rfp가 docs에 없으면 세 경로 모두 안 나온다.
    설정을 켜서(rfp_info 자체는 허용) file_id 범위만으로 걸러지는지 본다."""
    monkeypatch.setenv("INCLUDE_RFP_INFO", "1")
    docs = _long_rfp_docs()
    r1_index.index_notice("B30", "000", [*docs, doc(stale, LATE, K.RFP)])
    # 색인에는 있고, 범위를 좁히지 않으면 나온다 (테스트가 헛돌지 않는지 확인)
    assert stale in {r["file_id"] for r in S.qualification_evidence("B30", "000", EVAL, embed_client=emb)}
    assert stale in {r["file_id"] for r in S.search_documents("나중에 등록된 지역", "B30", "000", EVAL, embed_client=emb)}
    with_stale = [*docs, doc(stale, LATE, K.RFP)]
    assert f"file_id={stale}," in S.rfp_context("B30", "000", EVAL, docs=with_stale, embed_client=emb)

    ids = {d.file_id for d in docs}
    rows = S.qualification_evidence("B30", "000", EVAL, docs=docs, embed_client=emb)
    assert rows and {r["file_id"] for r in rows} <= ids
    text = S.rfp_context("B30", "000", EVAL, docs=docs, embed_client=emb)
    assert text and f"file_id={stale}," not in text and "나중에 등록된 문서" not in text
    hits = _tool(docs, "나중에 등록된 지역", "B30", EVAL, emb, monkeypatch)
    assert hits and {h["file_id"] for h in hits} <= ids


def test_kind_scope_is_decided_within_given_docs(emb):
    """docs에 공고서가 없으면, 색인에 남은 다른 공고서와 상관없이 ETC까지 본다."""
    r1_index.index_notice("B31", "000", [doc("f1", QUAL), doc("f2", QUAL, K.RFP), doc("f3", QUAL, K.ETC)])
    docs = [doc("f2", QUAL, K.RFP), doc("f3", QUAL, K.ETC)]
    rows = S.qualification_evidence("B31", "000", F, docs=docs, embed_client=emb)
    assert {r["file_id"] for r in rows} == {"f2", "f3"}


def test_only_ok_docs_are_in_scope_and_no_ok_doc_means_zero(emb, monkeypatch):
    r1_index.index_notice("B32", "000", [doc("f1", QUAL), doc("f2", QUAL, K.RFP)])
    rows = S.qualification_evidence("B32", "000", F, docs=[doc("f1", QUAL), _failed("f2")], embed_client=emb)
    assert {r["file_id"] for r in rows} == {"f1"}
    calls = emb.calls
    for docs in ([], [_failed("f1")]):  # 조건이 풀려 전체를 보면 안 된다
        assert S.qualification_evidence("B32", "000", F, docs=docs, embed_client=emb) == []
    assert S.search_documents("자격", "B32", "000", F, file_ids=[], embed_client=emb) == []
    assert _tool([_failed("f1")], "자격", "B32", F, emb, monkeypatch) == []
    assert emb.calls == calls  # 후보가 없으면 임베딩도 부르지 않음


def test_all_rfp_info_files_are_excluded_when_setting_is_off_without_docs(emb, monkeypatch):
    infos = ["rfp_info", "rfp_info_2", "rfp_info_12"]
    r1_index.index_notice("B33", "000", [doc("f1", QUAL), *(doc(i, LATE, K.RFP) for i in infos)])

    def found(**kw):
        return ({r["file_id"] for r in S.qualification_evidence("B33", "000", F, embed_client=emb, **kw)}
                | {r["file_id"] for r in S.search_documents("나중에 등록된 지역", "B33", "000", F, top_k=10, embed_client=emb)})
    assert found() == {"f1"}
    all_docs = [doc("f1", QUAL), *(doc(i, LATE, K.RFP) for i in infos)]
    assert found(docs=all_docs) == {"f1"}  # docs에 들어 있어도 설정이 꺼져 있으면 뺀다
    monkeypatch.setenv("INCLUDE_RFP_INFO", "1")
    assert found() == {"f1", *infos}


def test_without_docs_results_are_the_same_as_passing_every_indexed_doc(emb):
    docs = [doc("f1", _many_sections(20, "조항")), doc("f2", QUAL, K.RFP), doc("f3", QUAL, K.ETC),
            doc("prev_rfp", QUAL, K.RFP)]
    r1_index.index_notice("B34", "000", docs)
    none = S.qualification_evidence("B34", "000", F, embed_client=emb)
    assert none and none == S.qualification_evidence("B34", "000", F, docs=docs, embed_client=emb)
    assert none == S.qualification_evidence("B34", "000", F, docs=None, embed_client=emb)
    hits = S.search_documents("공동수급 자격", "B34", "000", F, top_k=50, embed_client=emb)
    assert hits and hits == S.search_documents("공동수급 자격", "B34", "000", F, top_k=50,
                                               file_ids=[d.file_id for d in docs], embed_client=emb)
    assert "prev_rfp" in {h["file_id"] for h in hits}  # docs를 안 주면 지금처럼 색인에 있는 것 모두


# ---------------------------------------------------------------- 범위 없는 호출 경고, 다시 색인한 파일

NO_SCOPE = "docs 없이 호출 — 검색 범위가 색인 전체(평가 모드 누출 위험)"


def test_calls_without_docs_warn_but_still_search(emb, caplog):
    d = doc("f1", QUAL)
    r1_index.index_notice("B40", "000", [d])
    with caplog.at_level("WARNING", logger=S.__name__):
        assert S.qualification_evidence("B40", "000", F, embed_client=emb)
        assert S.search_documents("자격", "B40", "000", F, embed_client=emb)
    warned = [r.getMessage() for r in caplog.records if NO_SCOPE in r.getMessage()]
    assert len(warned) == 2 and all("B40/000" in m for m in warned)
    assert "qualification_evidence" in warned[0] and "search_documents" in warned[1]
    caplog.clear()
    with caplog.at_level("WARNING", logger=S.__name__):  # 범위를 주면(빈 목록 포함) 경고하지 않음
        S.qualification_evidence("B40", "000", F, docs=[d], embed_client=emb)
        S.qualification_evidence("B40", "000", F, docs=[], embed_client=emb)
        S.search_documents("자격", "B40", "000", F, file_ids=["f1"], embed_client=emb)
        S.search_documents("자격", "B40", "000", F, file_ids=[], embed_client=emb)
    assert NO_SCOPE not in caplog.text


def test_old_chunks_are_not_found_after_content_changed(emb):
    old, new = doc("prev_rfp", QUAL + "\n예전 공고 문장", K.RFP), doc("prev_rfp", QUAL + "\n이번 공고 문장", K.RFP)
    r1_index.index_notice("B41", "000", [old])

    def texts():
        rows = S.qualification_evidence("B41", "000", F, docs=[new], embed_client=emb)
        rows += S.search_documents("공고 문장 자격", "B41", "000", F, file_ids=["prev_rfp"], embed_client=emb)
        return "\n".join(r["text"] for r in rows)
    assert "예전 공고 문장" in texts()
    assert r1_index.index_notice("B41", "000", [new])["reindexed"] == ["prev_rfp"]
    assert "이번 공고 문장" in texts() and "예전 공고 문장" not in texts()
