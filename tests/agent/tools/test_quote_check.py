from contracts.schemas import AttachmentKind, ParseStatus
from agent.sources.documents import Page, ParsedDocument
from agent.tools.quote_check import check_quote

DOC = ParsedDocument(
    file_id="f1", file_name="공고서.pdf", kind=AttachmentKind.NOTICE_DOC, parse_status=ParseStatus.SUCCESS,
    pages=[
        Page(page=1, text="입찰 공고"),
        Page(page=2, text="본 입찰은 소프트웨어사업자를 선정하지 못하여\n다시 발주하는 경우로서 「소프트웨어 진흥법」 제48조 제3항에 따라 대기업(상호출자제한기업집단 포함)인 소프트웨어 사업자의 입찰참여가 가능합니다."),
        Page(page=3, text="중소기업ㆍ소상공인확인서를 소지한 자"),
    ],
)


def test_exact_quote_with_newline_and_brackets():
    assert check_quote([DOC], "f1", 2, "다시 발주하는 경우로서 소프트웨어 진흥법 제48조 제3항에 따라")


def test_ellipsis_fragments_in_order():
    assert check_quote([DOC], "f1", 2, "선정하지 못하여 … 입찰참여가 가능합니다")
    assert check_quote([DOC], "f1", 2, "선정하지 못하여 ... 입찰참여가 가능합니다")
    assert not check_quote([DOC], "f1", 2, "입찰참여가 가능합니다 … 선정하지 못하여")


def test_adjacent_page_allowed_but_far_page_not():
    assert check_quote([DOC], "f1", 2, "중소기업·소상공인확인서를 소지한 자")
    assert not check_quote([DOC], "f1", 1, "중소기업ㆍ소상공인확인서")


def test_unknown_file_or_empty_quote_fails():
    assert not check_quote([DOC], "fX", 2, "입찰")
    assert not check_quote([DOC], "f1", 2, None)
    assert not check_quote([DOC], "f1", 2, " … ")
    assert not check_quote([DOC], "f1", 99, "입찰")


# ---- 인용 보정: LLM이 원문을 몇 글자 바꿔 옮긴 경우
def _hwp(text):
    from agent.sources.documents import Page, ParsedDocument
    from contracts.schemas import AttachmentKind, ParseStatus

    return ParsedDocument(file_id="f1", file_name="공고서.hwp", kind=AttachmentKind.NOTICE_DOC,
                          parse_status=ParseStatus.SUCCESS, unit="chunk", pages=[Page(page=1, text=text)])


SRC = ("2. 입찰참가자격\n 2-1. 아래의 자격을 모두 갖춘 자이어야 합니다. \n"
       "  ①「「국가종합전자조달시스템입찰참가자격등록규정」에 의하여 나라장터(G2B)에 입찰서제출 마감일 전일까지 "
       "다음 분야의 입찰참가자격을 모두 등록한 자.")


def test_snap_quote_replaces_slightly_changed_quote_with_original():
    from agent.tools.quote_check import check_quote, snap_quote

    doc = _hwp(SRC)
    llm = "입찰참가자격을 모두 갖춘 자이어야 합니다. ①「국가종합전자조달시스템입찰참가자격등록규정」에 의하여 나라장터(G2B)에"
    assert not check_quote([doc], "f1", 1, llm)
    text, ratio = snap_quote([doc], "f1", 1, llm)
    assert ratio >= 0.85 and text.startswith("아래의 자격을") and check_quote([doc], "f1", 1, text)


def test_snap_quote_leaves_unrelated_or_exact_quotes():
    from agent.tools.quote_check import snap_quote

    doc = _hwp(SRC)
    assert snap_quote([doc], "f1", 1, "대기업은 본 입찰에 참여할 수 없으며 중소기업자만 참여할 수 있습니다") is None
    assert snap_quote([doc], "f1", 1, "아래의 자격을 모두 갖춘 자이어야 합니다") is None  # 이미 일치
    assert snap_quote([doc], "f1", 1, "입찰참가자격을 … 등록한 자") is None  # '…'로 자른 인용은 건드리지 않음


def test_symbol_font_private_use_chars_ignored():
    # HWP 기호 글꼴의 가운뎃점·글머리표는 사용자 영역 문자(U+F09E 등)로 나온다(학자금 제안요청서)
    doc = DOC.model_copy(update={"pages": [Page(page=1, text=" 정제방안: 건별 수작업, 수정삭제재생성 등")]})
    assert check_quote([doc], "f1", 1, "정제방안: 건별 수작업, 수정·삭제·재생성 등")
