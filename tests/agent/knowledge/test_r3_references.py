import pytest
from openpyxl import Workbook

from agent.knowledge.r3_references import SHEET, apply_review, read_review

HEAD = ["공고번호", "판정(검토)", "신호(검토·코드)", "근거 문장(원문)", "known_at"]


def _xlsx(tmp_path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    path = tmp_path / "review.xlsx"
    wb.save(path)
    return path


def _template(*items):
    return {"records": [{"bid_no": b, "judgment": j, "review_status": "pending", "signals": ["옛 신호"], "reason": "옛 근거",
                         "known_at": None} for b, j in items]}


def test_review_overwrites_signals_reason_known_at_and_approves(tmp_path):
    review = read_review(_xlsx(tmp_path, [
        ["A", "불가", "불가-1, 불가-2", "새 근거", 20250109],
        ["B", "불가", "불가(지역제한, 규칙 코드 외)", "지역 근거", 20250110],
    ]))
    out = apply_review(_template(("A", "불가"), ("B", "불가")), review, "검토 완료")
    a, b = out["records"]
    assert a["signals"] == ["불가-1", "불가-2"] and a["reason"] == "새 근거" and a["known_at"] == 20250109
    assert a["review_status"] == "approved" and a["review_note"] == a["known_at_basis"] == "검토 완료"
    assert b["signals"] == ["불가(지역제한, 규칙 코드 외)"]  # 코드 밖 신호는 쪼개지 않는다


def test_judgment_mismatch_or_missing_notice_stops(tmp_path):
    review = read_review(_xlsx(tmp_path, [["A", "가능", "가능-2", "근거", 20250109]]))
    with pytest.raises(ValueError, match="판정"):
        apply_review(_template(("A", "불가")), review, "검토 완료")
    with pytest.raises(ValueError, match="공고가 다르다"):
        apply_review(_template(("A", "가능"), ("B", "불가")), review, "검토 완료")
