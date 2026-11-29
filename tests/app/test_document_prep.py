"""R1 문서 준비 (2026-11-29): 첫 바이트 형식 판별, 일반 zip 제외, PDF·HWP 중복 제거, 첨부 1~10, 제안요청정보(rfp_info) 설정.
네트워크·나라장터 API는 부르지 않는다 (다운로드와 HWP 추출은 가짜로 바꾼다)."""

import logging
import zipfile

import pytest

from app.schemas import Notice
from app.services import document_reader
from app.services.agent_bridge import build_analyze_request, map_attachments
from app.services.document_history import find_document
from tests.app.test_agent_bridge import prepared

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504


@pytest.fixture
def fake_download(tmp_path, monkeypatch):
    """read_document_structured가 받는 파일을 tmp_path에 만든다. 원본 download_document처럼 원래 확장자로 임시 파일을 만든다."""
    store = {}

    def download(url, filename):
        p = tmp_path / f"dl_{len(store)}{document_reader.Path(filename).suffix.lower()}"
        data = store[url]
        if callable(data):
            data(p)
        else:
            p.write_bytes(data)
        return p

    monkeypatch.setattr(document_reader, "download_document", download)
    return store


@pytest.fixture
def fake_hwp(monkeypatch):
    seen = []

    def read_hwp(path):
        seen.append(path.suffix)
        return "1. 입찰참가자격\n중소기업자만 참여"

    monkeypatch.setattr(document_reader, "read_hwp", read_hwp)
    return seen


def test_hwpx_named_file_with_hwp_content_is_read_as_hwp(fake_download, fake_hwp):
    # 장학재단 ISMP(R26BK01547046)처럼 확장자는 .hwpx인데 내용은 hwp(OLE)인 파일
    fake_download["u1"] = OLE
    r = document_reader.read_document_structured("u1", "제안요청서.hwpx")
    assert r["success"] is True and r["units"] and r["error"] is None
    assert fake_hwp == [".hwp"]  # extract_hwp가 hwp로 읽도록 임시 파일 확장자를 맞춤


def test_real_hwpx_is_read_as_hwpx(fake_download, fake_hwp):
    def make(p):
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("mimetype", "application/hwp+zip")
            z.writestr("Contents/section0.xml", "<p/>")
    fake_download["u1"] = make
    r = document_reader.read_document_structured("u1", "공고문.hwpx")
    assert r["success"] is True and fake_hwp == [".hwpx"]


def test_plain_zip_is_failed_not_read(fake_download, fake_hwp):
    def make(p):
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("안내문.pdf", "%PDF-1.4")
    fake_download["u1"] = make
    r = document_reader.read_document_structured("u1", "상생결제시스템 안내문.zip")
    assert r["success"] is False and r["error"] == "hwpx 구성이 없는 일반 zip" and r["units"] == []
    assert fake_hwp == []


def test_plain_zip_named_hwpx_is_also_failed(fake_download, fake_hwp):
    def make(p):
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("readme.txt", "x")
    fake_download["u1"] = make
    r = document_reader.read_document_structured("u1", "제안요청서.hwpx")
    assert r["success"] is False and r["error"] == "hwpx 구성이 없는 일반 zip"


def test_unknown_format_is_failed_without_raising(fake_download, fake_hwp):
    fake_download["u1"] = b"plain text"
    r = document_reader.read_document_structured("u1", "메모.txt")
    assert r["success"] is False and r["error"] == "지원하지 않는 문서 형식"


def test_pdf_by_first_bytes_even_with_wrong_extension(fake_download, monkeypatch):
    monkeypatch.setattr(document_reader, "read_pdf_pages", lambda path: [{"unit_type": "page", "unit_no": 1, "text": "본문"}])
    fake_download["u1"] = b"%PDF-1.7\n..."
    r = document_reader.read_document_structured("u1", "공고서.hwp")
    assert r["success"] is True and r["location_type"] == "page"


def test_extension_is_used_only_when_first_bytes_are_unclear(fake_download, fake_hwp):
    # 빈 파일은 첫 바이트로 판별이 안 되므로 확장자(.hwp)로 정한다 (rag.common.filetype 규칙)
    fake_download["u1"] = b""
    r = document_reader.read_document_structured("u1", "공고문.hwp")
    assert fake_hwp == [".hwp"] and r["success"] is True


def _notice(**files):
    base = {"file_1_name": None, "file_1_url": None, "file_2_name": None, "file_2_url": None}
    return prepared(**{**base, **files}).notice


def test_same_name_pdf_and_hwp_keeps_only_hwp(caplog):
    n = _notice(file_1_name="입찰공고문.hwp", file_1_url="https://f/1",
                file_2_name="입찰공고문.pdf", file_2_url="https://f/2",
                file_3_name="제안요청서.pdf", file_3_url="https://f/3")
    with caplog.at_level(logging.INFO, logger="app.services.agent_bridge"):
        atts = map_attachments(n)
    assert [(a.file_id, a.file_name) for a in atts] == [("f1", "입찰공고문.hwp"), ("f3", "제안요청서.pdf")]
    assert "입찰공고문.pdf" in caplog.text  # 뺀 PDF는 로그에 남긴다


def test_same_name_pdf_and_hwpx_keeps_only_hwpx():
    n = _notice(file_1_name="공고서.pdf", file_1_url="https://f/1", file_2_name="공고서.hwpx", file_2_url="https://f/2")
    assert [a.file_id for a in map_attachments(n)] == ["f2"]


def test_attachments_4_to_10_are_passed():
    files = {}
    for i in range(1, 11):
        files[f"file_{i}_name"] = f"{i}. 첨부{i}.hwp"
        files[f"file_{i}_url"] = f"https://f/{i}"
    req = build_analyze_request(prepared(**files), request_id="r1")
    assert [a.file_id for a in req.attachments] == [f"f{i}" for i in range(1, 11)]


def test_rfp_in_attachment_7_is_found_so_no_previous_rfp_needed():
    n = _notice(file_1_name="입찰공고문.hwp", file_1_url="https://f/1",
                file_7_name="7. 제안요청서(최종).hwp", file_7_url="https://f/7")
    assert find_document(n, "rfp") == {"name": "7. 제안요청서(최종).hwp", "url": "https://f/7"}


RFP_INFO = {"name": "제안요청서(추가 수집).hwp", "url": "https://rfp-info/1"}


def test_rfp_info_is_left_out_by_default(monkeypatch):
    monkeypatch.delenv("INCLUDE_RFP_INFO", raising=False)
    req = build_analyze_request(prepared(), request_id="r1", rfp_info=RFP_INFO)
    assert "rfp_info" not in [a.file_id for a in req.attachments]


def test_rfp_info_is_added_when_setting_is_on(monkeypatch):
    monkeypatch.setenv("INCLUDE_RFP_INFO", "1")
    req = build_analyze_request(prepared(), request_id="r1", rfp_info=RFP_INFO)
    assert req.attachments[-1].file_id == "rfp_info" and req.attachments[-1].file_name == RFP_INFO["name"]


def test_notice_without_extra_files_is_unchanged():
    # 기존 공고(첨부 1~3만)는 결과가 같다
    req = build_analyze_request(prepared(), request_id="r1")
    assert [(a.file_id, a.file_name) for a in req.attachments] == [("f1", "입찰공고문.hwp"), ("f2", "제안요청서.pdf")]
    assert Notice.model_fields.keys() >= {f"file_{i}_url" for i in range(1, 11)}
