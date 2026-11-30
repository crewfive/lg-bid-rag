from contracts.schemas import AttachmentKind, NoticeKind, ParseStatus, ScreenValue
from tests.fixtures import FixtureDocumentSource
from agent.tools.document_search import find_qualification_pages, search_documents
from agent.tools.quote_check import check_quote
from tests.fixtures import list_fixtures, load_fixture_request

ALL = {"fx_forecast_reissue", "fx_edufine_pmo", "fx_kosaf_ismp", "fx_kimst_maint", "fx_patent_research"}


def docs_for(fid):
    req = load_fixture_request(fid)
    src = FixtureDocumentSource()
    return req, [src.fetch(a) for a in req.attachments]


def test_all_fixtures_validate_and_documents_resolve():
    assert set(list_fixtures()) == ALL
    for fid in ALL:
        req, docs = docs_for(fid)
        assert req.notice_id == fid
        kinds = {d.kind for d in docs if d.parse_status is ParseStatus.SUCCESS}
        assert {AttachmentKind.NOTICE_DOC, AttachmentKind.RFP} <= kinds


def test_kosaf_is_self_notice_with_no_field():
    req = load_fixture_request("fx_kosaf_ismp")
    assert req.notice.notice_kind is NoticeKind.SELF
    assert req.screen_values.large_company_allowed is ScreenValue.NO_FIELD


def test_kimst_has_failed_sme_attachment():
    _, docs = docs_for("fx_kimst_maint")
    failed = [d for d in docs if d.parse_status is ParseStatus.FAILED]
    assert failed and "중기간" in failed[0].file_name and failed[0].fail_reason


def test_fixture_evidence_quotes_exist_in_documents():
    _, docs = docs_for("fx_forecast_reissue")
    assert check_quote(docs, "f1", 2, "소프트웨어사업자를 선정하지 못하여 다시 발주하는 경우로서")
    _, docs = docs_for("fx_edufine_pmo")
    assert check_quote(docs, "f1", 3, "매출액 8천억원 이상인 대기업 소프트웨어 사업자는 본 입찰에 참여할 수 없으며")


def test_document_search_and_qualification_pages():
    _, docs = docs_for("fx_kosaf_ismp")
    hits = search_documents(docs, "상호출자제한 기업집단 참여 가능", kind=AttachmentKind.RFP)
    assert hits and hits[0]["file_id"] == "f2"
    pages = find_qualification_pages(docs)
    assert any(p["file_id"] == "f2" for p in pages) and any(p["file_id"] == "f1" for p in pages)
