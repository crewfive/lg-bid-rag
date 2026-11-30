from pathlib import Path

from app.services import document_reader


class _Page:
    def __init__(self, text):
        self._text = text

    def extract_text(self):
        return self._text


class _Reader:
    def __init__(self, path):
        self.pages = [_Page("본\x00입찰은\x00소프트웨어사업자를"), _Page(None)]


def test_pdf_nul_characters_are_turned_into_spaces(monkeypatch):
    """R26BK01353779 공고서: pypdf가 단어 사이 공백을 NUL(\\x00)로 추출해 인용 대조가 전부 실패했음."""
    monkeypatch.setattr(document_reader, "PdfReader", _Reader)
    pages = document_reader.read_pdf_pages(Path("x.pdf"))
    assert pages[0]["text"] == "본 입찰은 소프트웨어사업자를"
    assert pages[1]["text"] == ""
    assert document_reader.read_pdf(Path("x.pdf")) == "본 입찰은 소프트웨어사업자를"
