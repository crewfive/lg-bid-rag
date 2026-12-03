"""R3 선례 참고 JSON 초안(pending)에 데이터 담당 검토본(xlsx)을 덮어써 승인 판을 만든다.

검토본 '판단선례 72건' 시트의 판정(검토)·신호(검토·코드)·근거 문장(원문)·known_at을 공고번호로 붙인다.
판정이 초안과 다르거나 건수가 다르면 멈춘다(검토는 판정을 바꾸지 않았다는 전제, 바뀌면 사람이 확인).
문서 판(documents_sha256)은 초안 것을 그대로 쓴다. 다른 판이면 load_reference_records가 거부한다.

    python -m agent.knowledge.r3_references <초안.json> <검토본.xlsx> <출력.json>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SHEET = "판단선례 72건"
CODE = re.compile(r"(?:가능|불가|보류)-\d+")


def read_review(xlsx: Path) -> dict[str, dict]:
    from openpyxl import load_workbook

    rows = list(load_workbook(xlsx, read_only=True)[SHEET].iter_rows(values_only=True))
    ix = {k: i for i, k in enumerate(rows[0])}
    out = {}
    for r in rows[1:]:
        if not r[ix["공고번호"]]:
            continue
        sig = r[ix["신호(검토·코드)"]] or ""
        out[r[ix["공고번호"]]] = {
            "judgment": r[ix["판정(검토)"]],
            "signals": CODE.findall(sig) or [sig],  # 규칙 코드 밖 신호(지역 제한)는 문구 그대로
            "reason": r[ix["근거 문장(원문)"]],
            "known_at": int(r[ix["known_at"]]),
        }
    return out


def apply_review(template: dict, review: dict[str, dict], basis: str) -> dict:
    records = template["records"]
    if len(records) != len(review) or {r["bid_no"] for r in records} != set(review):
        raise ValueError(f"초안 {len(records)}건과 검토본 {len(review)}건의 공고가 다르다")
    for r in records:
        rv = review[r["bid_no"]]
        if rv["judgment"] != r["judgment"]:
            raise ValueError(f"{r['bid_no']}: 판정이 초안({r['judgment']})과 검토본({rv['judgment']})에서 다르다")
        r.update(review_status="approved", review_note=basis, known_at_basis=basis,
                 signals=rv["signals"], reason=rv["reason"], known_at=rv["known_at"])
    return template


def build(template_path: Path, xlsx: Path, out: Path) -> None:
    basis = f"데이터 담당 검토 완료({xlsx.name}). known_at = 공고 게시일, 게시일 이후 정보(개찰 결과 등) 제외"
    data = apply_review(json.loads(template_path.read_text(encoding="utf-8")), read_review(xlsx), basis)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"R3 참고 {len(data['records'])}건 approved → {out}")


if __name__ == "__main__":
    build(*(Path(a) for a in sys.argv[1:4]))
