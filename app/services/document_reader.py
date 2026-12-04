import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import requests
from pypdf import PdfReader

from rag.common.filetype import detect_format
from extract_hwp import (
    extract_text_from_hwp,
)


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 "
        "(Windows NT 10.0; Win64; x64)"
    ),
    "Referer": "https://www.g2b.go.kr/",
}


def download_document(
    url: str,
    filename: str,
) -> Path:
    """
    나라장터 첨부파일을 임시 파일로 다운로드한다.
    file:// 주소(수집해 둔 제안요청정보 파일)는 내려받지 않고 로컬 파일을 임시 파일로 복사한다.
    호출한 쪽(read_document_structured)이 읽은 뒤 임시 파일을 지우므로 원본은 남는다 (2026-11-30).
    """

    suffix = Path(filename).suffix.lower()

    if url.startswith("file:"):
        source = Path(url2pathname(urlparse(url).path))
        temp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        temp.close()
        shutil.copyfile(source, temp.name)
        return Path(temp.name)

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=40,
    )

    response.raise_for_status()

    temp = tempfile.NamedTemporaryFile(
        delete=False,
        suffix=suffix,
    )

    temp.write(
        response.content
    )

    temp.close()

    return Path(temp.name)


def _extract_pdf_page_text(
    page,
) -> str:
    """
    PDF 한 쪽의 텍스트를 추출한다.

    일부 PDF는 pypdf가 단어 사이 공백을
    NUL 문자(\\x00)로 추출한다.
    (예: R26BK01353779 입찰공고서)
    그대로 두면 Agent 프롬프트가 깨지고
    인용문 원문 대조가 모두 실패하므로 공백으로 바꾼다.
    """

    text = (
        page.extract_text()
        or ""
    )

    return text.replace(
        "\x00",
        " ",
    )


def read_hwp(
    path: Path,
) -> str:

    text, error = (
        extract_text_from_hwp(
            str(path)
        )
    )

    if error:
        raise RuntimeError(
            f"HWP 텍스트 추출 실패: {error}"
        )

    return text or ""


        


def _split_text_chunks(
    text: str,
    chunk_size: int = 3000,
    overlap: int = 300,
) -> list[dict]:
    """
    페이지 경계를 알 수 없는 문서를
    일정 크기의 구간으로 나눈다.
    """

    if not text:
        return []

    chunks = []

    start = 0
    number = 1

    while start < len(text):

        end = min(
            start + chunk_size,
            len(text),
        )

        chunk_text = text[
            start:end
        ]

        chunks.append({
            "unit_type": "chunk",
            "unit_no": number,
            "start_char": start,
            "end_char": end,
            "text": chunk_text,
        })

        if end >= len(text):
            break

        start = max(
            end - overlap,
            start + 1,
        )

        number += 1

    return chunks

def read_pdf_pages(
    path: Path,
) -> list[dict]:

    reader = PdfReader(
        str(path)
    )

    pages = []

    for page_no, page in enumerate(
        reader.pages,
        start=1,
    ):

        text = _extract_pdf_page_text(
            page
        )

        pages.append({
            "unit_type": "page",
            "unit_no": page_no,
            "text": text,
        })

    return pages

def read_document_structured(
    url: str,
    filename: str,
) -> dict:
    """
    문서를 다운로드하고
    페이지 또는 구간 단위로 구조화한다.

    PDF:
        실제 page 단위

    HWP/HWPX:
        페이지 경계가 보존되지 않으면
        chunk 단위
    """

    path = download_document(
        url,
        filename,
    )

    extension = (
        Path(filename)
        .suffix
        .lower()
    )

    fmt = None  # 결과의 "format": 첫 바이트(안 되면 확장자)로 판별한 형식 (2026-11-29)

    try:

        # 형식은 첫 바이트로 정한다. 첫 바이트로 판별이 안 될 때만 확장자를 쓴다 (2026-11-29, rag.common.filetype).
        # 예: 확장자는 .hwpx인데 내용은 hwp(OLE)인 파일. extract_hwp가 확장자로 hwp/hwpx를 고르므로
        # 임시 파일 확장자를 판별한 형식에 맞춘다.
        fmt = detect_format(path)

        if fmt in {"hwp", "hwpx"} and path.suffix.lower() != f".{fmt}":
            renamed = path.with_suffix(f".{fmt}")
            path.rename(renamed)
            path = renamed

        # -------------------------
        # PDF
        # -------------------------

        if fmt == "pdf":

            units = read_pdf_pages(
                path
            )

            full_text = "\n\n".join(
                unit["text"]
                for unit in units
            )

            return {
                "success": True,
                "filename": filename,
                "extension": extension,
                "format": fmt,

                "location_type":
                    "page",

                "unit_count":
                    len(units),

                "text_length":
                    len(full_text),

                "text":
                    full_text,

                "units":
                    units,

                "error":
                    None,
            }

        # -------------------------
        # HWP / HWPX
        # -------------------------

        if fmt in {
            "hwp",
            "hwpx",
        }:

            text = read_hwp(
                path
            )

            # 일부 추출 결과에서
            # form-feed가 실제 페이지 구분으로
            # 유지되는 경우
            page_parts = [
                part.strip()
                for part
                in text.split("\f")
                if part.strip()
            ]

            if len(page_parts) > 1:

                units = []

                for index, page_text in enumerate(
                    page_parts,
                    start=1,
                ):

                    units.append({
                        "unit_type":
                            "page",

                        "unit_no":
                            index,

                        "text":
                            page_text,
                    })

                location_type = "page"

            else:

                # 실제 페이지 경계를
                # 알 수 없는 경우
                # 가짜 페이지 번호를 만들지 않는다.
                units = _split_text_chunks(
                    text
                )

                location_type = "chunk"

            return {
                "success": True,

                "filename":
                    filename,

                "extension":
                    extension,
                "format": fmt,

                "location_type":
                    location_type,

                "unit_count":
                    len(units),

                "text_length":
                    len(text),

                "text":
                    text,

                "units":
                    units,

                "error":
                    None,
            }

        return {
            "success": False,
            "filename": filename,
            "extension": extension,
            "format": fmt,
            "location_type": None,
            "unit_count": 0,
            "text_length": 0,
            "text": "",
            "units": [],
            "error": (
                "hwpx 구성이 없는 일반 zip"
                if fmt == "zip"
                else "지원하지 않는 문서 형식"
            ),
        }

    except Exception as e:

        return {
            "success": False,
            "filename": filename,
            "extension": extension,
            "format": fmt,
            "location_type": None,
            "unit_count": 0,
            "text_length": 0,
            "text": "",
            "units": [],
            "error": str(e),
        }

    finally:

        try:
            path.unlink()

        except OSError:
            pass
