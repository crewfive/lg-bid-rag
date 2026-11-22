"""파일 형식 판별. 첫 바이트로 보고, 판별이 안 될 때만 확장자를 쓴다."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

FORMATS = ("hwp", "hwpx", "pdf", "zip", "unknown")

_OLE_MAGIC = b"\xd0\xcf\x11\xe0"
_PDF_MAGIC = b"%PDF"
_ZIP_MAGIC = b"PK"
_HWPX_MIMETYPE = "application/hwp+zip"
_EXT_MAP = {".hwp": "hwp", ".hwpx": "hwpx", ".pdf": "pdf", ".zip": "zip"}


def _is_hwpx(zf: zipfile.ZipFile) -> bool:
    names = zf.namelist()
    if "mimetype" in names:
        try:
            mimetype = zf.read("mimetype").decode("ascii", errors="ignore").strip()
        except Exception:
            mimetype = ""
        if mimetype.startswith(_HWPX_MIMETYPE):
            return True
    return any(n.startswith("Contents/") for n in names)


def _by_extension(path: Path) -> str:
    return _EXT_MAP.get(path.suffix.lower(), "unknown")


def detect_format(path: str | os.PathLike) -> str:
    """"hwp" | "hwpx" | "pdf" | "zip" | "unknown".

    - D0 CF 11 E0 → hwp
    - %PDF (앞 1024바이트 안) → pdf
    - PK → 압축 안에 hwpx 구성(mimetype이 application/hwp+zip, 또는 Contents/ 폴더)이 있으면 hwpx, 아니면 zip
    - 위로 판별이 안 되면(빈 파일, 깨진 압축 등) 확장자로
    파일을 읽을 수 없으면 OSError가 그대로 난다.
    """
    p = Path(path)
    with open(p, "rb") as f:
        head = f.read(1024)

    if head.startswith(_OLE_MAGIC):
        return "hwp"
    if head.startswith(_ZIP_MAGIC):
        # 압축 안 파일 내용에 %PDF가 있을 수 있으므로 PDF보다 먼저 본다.
        try:
            with zipfile.ZipFile(p) as zf:
                return "hwpx" if _is_hwpx(zf) else "zip"
        except (zipfile.BadZipFile, OSError):
            return _by_extension(p)
    if _PDF_MAGIC in head:
        return "pdf"
    return _by_extension(p)
