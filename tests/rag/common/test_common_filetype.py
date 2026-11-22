import io
import zipfile

import pytest

from rag.common import detect_format


def _zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


HWPX_MIMETYPE = _zip_bytes({"mimetype": "application/hwp+zip", "version.xml": "<v/>"})
HWPX_CONTENTS = _zip_bytes({"Contents/section0.xml": "<s/>"})
PLAIN_ZIP = _zip_bytes({"a.txt": "hello", "b/c.pdf": "%PDF-1.4"})
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"


@pytest.mark.parametrize(
    "name, data, expected",
    [
        ("a.hwp", OLE, "hwp"),
        ("a.pdf", OLE, "hwp"),  # 확장자보다 바이트 우선
        ("a.bin", PDF, "pdf"),
        ("a.hwp", b"\n\n" + PDF, "pdf"),
        ("a.hwpx", HWPX_MIMETYPE, "hwpx"),
        ("a.zip", HWPX_CONTENTS, "hwpx"),
        ("a.hwpx", PLAIN_ZIP, "zip"),
        ("a.zip", PLAIN_ZIP, "zip"),
        # 바이트로 판별이 안 되면 확장자
        ("a.HWP", b"garbage", "hwp"),
        ("a.hwpx", b"", "hwpx"),
        ("a.pdf", b"PK broken", "pdf"),
        ("a.txt", b"garbage", "unknown"),
        ("noext", b"", "unknown"),
    ],
)
def test_detect_format(tmp_path, name, data, expected):
    p = tmp_path / name
    p.write_bytes(data)
    assert detect_format(p) == expected
    assert detect_format(str(p)) == expected


def test_missing_file_raises(tmp_path):
    with pytest.raises(OSError):
        detect_format(tmp_path / "nope.pdf")
