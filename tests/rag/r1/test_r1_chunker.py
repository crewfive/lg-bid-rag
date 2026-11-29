"""R1 청크 규칙 단위 테스트 (지시문 '청크' 절 1~11). 실제 공고와의 회귀 비교는 experiments 기준이라 여기 두지 않는다."""

import logging

from agent.sources.documents import Page, ParsedDocument
from app.services.document_reader import _split_text_chunks
from contracts.schemas import AttachmentKind, ParseStatus
from rag.r1.chunker import (
    MAX_CHARS,
    Line,
    chunk_document,
    chunk_pages,
    clean_paras_c,
    is_pdf_document,
    sections_c,
)


def lines_of(text, page=1):
    return [Line(t, page, page) for t in text.split("\n")]


def chunks_of(text, *, is_pdf=False, unit="page"):
    return chunk_pages(bid_no="B", bid_ord="000", file_id="f1", kind="RFP", is_pdf=is_pdf, unit=unit, pages=[(1, text)])


def test_bare_number_head_needs_1_or_within_plus_3():
    # 숫자만 있는 줄 + 다음 줄 제목: 1이거나 앞 번호보다 크고 +3 이내만 머리 (해양AI 000차 10 → 13 대응)
    text = "1\n사업개요 안내\n내용 하나\n4\n입찰참가자격 안내\n내용 둘\n9\n제안서 작성요령 안내\n내용 셋"
    _, bare = clean_paras_c(lines_of(text), is_pdf=False)
    assert [(n, ok) for n, _, ok, _ in bare] == [("1", True), ("4", True), ("9", False)]


def test_bare_number_followed_by_unit_word_is_not_head():
    _, bare = clean_paras_c(lines_of("1\n식 일괄 구매\n본문"), is_pdf=False)
    assert bare[0][2] is False and "단위어" in bare[0][3]


def test_fixed_level_order_and_circled_number_by_position():
    text = "1. 총칙\n① 목적\n가. 세부 사항\n본문\n2. 사업범위\n2-1 세부 범위\n본문"
    paras, _ = clean_paras_c(lines_of(text), is_pdf=False)
    paths = [u.path for u in sections_c(paras)]
    assert ["1. 총칙", "① 목적", "가. 세부 사항"] in paths  # ① 아래에 가.가 오면 ①이 가.보다 위
    assert ["2. 사업범위", "2-1 세부 범위"] in paths       # N-M은 같은 번호 N. 바로 아래


def test_bullets_are_not_section_boundaries():
    paras, _ = clean_paras_c(lines_of("1. 입찰참가자격\n□ 중소기업\n○ 소상공인\n※ 참고"), is_pdf=False)
    units = sections_c(paras)
    assert len(units) == 1 and units[0].path == ["1. 입찰참가자격"]


def test_short_sibling_sections_are_merged_with_pipe_path():
    text = "1. 상위 조항\n가. 짧은 하나\n본문 a\n나. 짧은 둘\n본문 b"
    chunks = chunks_of(text)
    assert len(chunks) == 1
    assert chunks[0].metadata["section_path"] == "1. 상위 조항 > 가. 짧은 하나 | 나. 짧은 둘"


def test_long_section_is_split_within_800_chars():
    body = "\n".join(f"{i}번째 문장은 사업 범위와 과업 내용을 설명합니다." * 3 for i in range(60))
    chunks = chunks_of("1. 과업 범위\n" + body)
    assert len(chunks) > 1 and all(len(c.text) <= MAX_CHARS for c in chunks)
    assert all(c.metadata["section_path"].startswith("1. 과업 범위") for c in chunks)


def test_text_is_original_lines_and_title_prefix_is_index_only():
    # PDF: 줄 잇기·쪽 번호 줄 지우기는 색인용(index_text)에만. text는 원문 줄 그대로
    text = "Ⅰ. 사업 개요\n1. 입찰참가자격\n본 입찰은 소프트웨어사업자로\n신고한 업체만 참가할 수 있음\n- 3 -"
    chunks = chunks_of(text, is_pdf=True)
    assert "\n".join(c.text for c in chunks) == text
    joined = [c for c in chunks if "소프트웨어사업자로 신고한" in c.index_text]
    assert joined and "- 3 -" not in joined[0].index_text
    assert all(not c.text.startswith("[") for c in chunks)


def _hwp_text(n=7000):
    lines, i = [], 0
    while sum(len(x) + 1 for x in lines) < n:
        lines.append(f"{i // 20 + 1}. 조항 {i}" if i % 20 == 0 else f"문장 {i}: 과업 수행 계획과 인력 투입 일정을 적는다.")
        i += 1
    return "\n".join(lines)


def test_hwp_overlap_is_removed_and_boundary_pages_are_recorded():
    text = _hwp_text()
    units = _split_text_chunks(text)  # 원본과 같은 3000자 구간, 300자 겹침
    assert len(units) >= 3
    chunks = chunk_pages(bid_no="B", bid_ord="000", file_id="f1", kind="RFP", is_pdf=False, unit="chunk",
                         pages=[(u["unit_no"], u["text"]) for u in units])
    assert "\n".join(c.text for c in chunks) == text  # 겹친 300자가 두 번 들어가지 않음
    assert any(c.metadata["page_start"] < c.metadata["page_end"] for c in chunks)  # 구간 경계를 넘는 청크


def test_hwp_irregular_segments_skip_overlap_removal_with_warning(caplog):
    pages = [(1, "1. 첫 조항\n" + "가" * 100), (2, "2. 둘째 조항\n" + "나" * 100)]  # 3000자가 아닌 구간
    with caplog.at_level(logging.WARNING, logger="rag.r1.chunker"):
        chunks = chunk_pages(bid_no="B", bid_ord="000", file_id="f9", kind="ETC", is_pdf=False, unit="chunk",
                             pages=pages, name="이상한.hwp")
    assert "겹침 제거를 건너뜀" in caplog.text and "이상한.hwp" in caplog.text
    assert "\n".join(c.text for c in chunks) == pages[0][1] + "\n" + pages[1][1]  # 오류 없이 겹친 채로(그대로) 청크


def _doc(fmt=None, name="공고문.pdf", ok=True):
    return ParsedDocument(file_id="f1", file_name=name, kind=AttachmentKind.NOTICE_DOC,
                          parse_status=ParseStatus.SUCCESS if ok else ParseStatus.FAILED,
                          pages=[Page(page=1, text="1. 입찰참가자격\n본문")], fmt=fmt)


def test_pdf_detection_uses_detected_format_first():
    assert is_pdf_document(_doc(fmt="pdf", name="공고문.hwp")) is True
    assert is_pdf_document(_doc(fmt="hwp", name="공고문.pdf")) is False
    assert is_pdf_document(_doc(fmt=None, name="공고문.pdf")) is True  # 형식을 모르는 이전 공급자만 확장자로


def test_chunk_document_metadata_and_failed_doc():
    c = chunk_document(_doc(fmt="pdf"), bid_no="R1", bid_ord="000")[0]
    assert c.id == "R1:000:f1:1"
    assert c.metadata == {"bid_no": "R1", "bid_ord": "000", "file_id": "f1", "kind": "NOTICE_DOC", "page_start": 1,
                          "page_end": 1, "section_path": "1. 입찰참가자격", "is_table": False, "text_type": "source"}
    assert chunk_document(_doc(ok=False), bid_no="R1", bid_ord="000") == []
