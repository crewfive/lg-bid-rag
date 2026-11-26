"""Verify review list counts come from complete, successful API responses."""

import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
import api_client  # noqa: E402


def _app(page):
    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=30)
    app.session_state["page"] = page
    return app.run()


def test_hitl_one_reads_beyond_first_api_page(monkeypatch):
    items = [
        {"result_key": f"BID-{index}:000", "bid_no": f"BID-{index}",
         "bid_order": "000", "name": f"공고 {index}",
         "workflow_status": "human_review_required", "status": "WAITING_HUMAN"}
        for index in range(51)
    ]
    offsets = []

    def listing(limit=50, offset=0):
        offsets.append(offset)
        return {"items": items[offset:offset + limit]}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", listing)
    app = _app("human_review_list")

    assert not app.exception, app.exception
    assert offsets == [0, 50]
    assert next(metric.value for metric in app.metric
                if metric.label == "참가 자격 확인 대기") == "51"
    assert sum((button.key or "").startswith("human_review_")
               for button in app.button) == 51


@pytest.mark.parametrize("fails,expected", [(False, "0"), (True, "-")])
def test_hitl_two_distinguishes_empty_list_from_fetch_error(monkeypatch, fails, expected):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})

    def listing(limit=50, offset=0):
        if fails:
            raise api_client.APIError("조회 실패")
        return {"items": []}

    monkeypatch.setattr(api_client, "get_analysis_list", listing)
    app = _app("final_review")

    assert not app.exception, app.exception
    assert next(metric.value for metric in app.metric
                if metric.label == "최초 검토 대기") == expected
    assert any("조회 실패" in error.value for error in app.error) == fails
