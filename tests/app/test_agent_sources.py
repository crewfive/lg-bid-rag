from app.services import agent_sources
from app.services.agent_sources import G2BDocumentSource
from contracts.schemas import Attachment, AttachmentKind, ParseStatus


def test_hwp_chunks_become_sections(monkeypatch):
    monkeypatch.setattr(agent_sources, "read_document_structured", lambda url, name: {
        "success": True, "location_type": "chunk",
        "units": [{"unit_no": 1, "text": "가"}, {"unit_no": 2, "text": "나"}],
    })
    doc = G2BDocumentSource().fetch(Attachment(file_id="f1", file_name="입찰공고문.hwp", url="https://x"))
    assert doc.ok and doc.kind is AttachmentKind.NOTICE_DOC
    assert doc.unit == "chunk" and doc.page_text(2) == "나"


def test_download_error_becomes_failed_document(monkeypatch):
    def boom(url, name):
        raise ConnectionError("timeout")

    monkeypatch.setattr(agent_sources, "read_document_structured", boom)
    doc = G2BDocumentSource().fetch(Attachment(file_id="f2", file_name="제안요청서.pdf", url="https://x"))
    assert doc.parse_status is ParseStatus.FAILED and "다운로드 실패" in doc.fail_reason
