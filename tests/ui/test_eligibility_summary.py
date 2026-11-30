"""참가 자격 카드의 확인 필요 여부 표시를 검증한다."""

import json
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
import api_client  # noqa: E402


@pytest.mark.parametrize("overall,expected", [
    ("NEEDS_CHECK", "있음"),
    ("ELIGIBLE", "없음"),
    ("INELIGIBLE", "없음"),
    (None, "정보 없음"),
    ("UNKNOWN", "정보 없음"),
])
def test_confirmation_needed_uses_overall(monkeypatch, overall, expected):
    result = json.loads((ROOT / "tests/samples/analysis_result_done.json").read_text(encoding="utf-8"))
    result["eligibility"]["overall"] = overall
    result["eligibility"]["unconfirmed"] = False
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis", lambda *_: {"result": result})

    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=15)
    app.session_state["page"] = "detail"
    app.session_state["selected_bid"] = "TEST-ELIGIBILITY"
    app.session_state["selected_bid_order"] = "000"
    app.run()

    assert not app.exception, app.exception
    card = next(element.value for element in app.markdown if 'class="detail-summary-grid"' in element.value)
    assert '<span class="detail-summary-label">확인 필요 여부</span>' in card
    assert f'<span class="detail-summary-text">{expected}</span>' in card


def test_confirmation_needed_with_empty_eligibility_object(monkeypatch):
    result = json.loads((ROOT / "tests/samples/analysis_result_done.json").read_text(encoding="utf-8"))
    result["eligibility"] = {}
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis", lambda *_: {"result": result})

    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=15)
    app.session_state["page"] = "detail"
    app.session_state["selected_bid"] = "TEST-ELIGIBILITY"
    app.session_state["selected_bid_order"] = "000"
    app.run()

    assert not app.exception, app.exception
    card = next(element.value for element in app.markdown if 'class="detail-summary-grid"' in element.value)
    assert '<span class="detail-summary-text">정보 없음</span>' in card
