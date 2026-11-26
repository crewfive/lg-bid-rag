"""분석 목록은 전체 조회 결과에 필터를 적용한 뒤 10건씩 표시한다."""

import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
import api_client  # noqa: E402


def test_analysis_pagination_uses_all_api_pages_and_resets_on_filter(monkeypatch):
    items = [
        {"bid_no": f"BID-{index:02d}", "bid_order": "000", "result_key": f"BID-{index:02d}_000",
         "name": f"공고 {index:02d}", "org": "기관", "workflow_status": "completed"}
        for index in range(65)
    ]
    offsets = []

    def listing(limit=50, offset=0):
        offsets.append(offset)
        page = items[offset:offset + limit]
        return {"count": len(page), "items": page}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", listing)
    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=20)
    app.run()

    assert not app.exception, app.exception
    assert offsets == [0, 50]
    assert next(metric.value for metric in app.metric if metric.label == "전체 공고") == "65"
    assert sum((button.key or "").startswith("analysis_notice_name_") for button in app.button) == 10
    assert any("1 / 7 페이지" in markdown.value for markdown in app.markdown)
    assert next(button for button in app.button if button.key == "analysis_previous_page").disabled

    next(button for button in app.button if button.key == "analysis_next_page").click().run()
    assert not app.exception, app.exception
    assert app.session_state["analysis_page"] == 2
    assert sum((button.key or "").startswith("analysis_notice_name_") for button in app.button) == 10
    assert any("2 / 7 페이지" in markdown.value for markdown in app.markdown)

    next(field for field in app.selectbox if field.key == "analysis_status_filter").set_value("분석 완료").run()
    assert not app.exception, app.exception
    assert app.session_state["analysis_page"] == 1

    app.session_state["analysis_page"] = 7
    app.run()
    assert not app.exception, app.exception
    assert sum((button.key or "").startswith("analysis_notice_name_") for button in app.button) == 5
    assert next(button for button in app.button if button.key == "analysis_next_page").disabled

    next(field for field in app.text_input if field.key == "analysis_search").set_value("공고 6").run()
    assert not app.exception, app.exception
    assert app.session_state["analysis_page"] == 1
    assert sum((button.key or "").startswith("analysis_notice_name_") for button in app.button) == 5
    assert not any(button.key == "analysis_next_page" for button in app.button)


def test_analysis_status_filters_match_displayed_states(monkeypatch):
    states = [
        ("ANALYZING", "analyzing", "DONE", "proceed"),
        ("RESUMED", "resumed", "WAITING_HUMAN", None),
        ("REANALYZING", "reanalyzing", "DONE", "exclude"),
        ("HITL1", "human_review_required", "WAITING_HUMAN", None),
        ("HITL2", "completed", "DONE", None),
        ("DONE", None, "DONE", None),
        ("PROCEED", "final_proceed", "DONE", "proceed"),
        ("HOLD", "final_hold", "DONE", "hold"),
        ("EXCLUDED", "final_excluded", "DONE", "exclude"),
        ("EARLY", "stopped", "EARLY_EXIT", None),
        ("FAILED", "failed", "FAILED", None),
    ]
    items = [
        {"bid_no": bid_no, "bid_order": "000", "result_key": f"{bid_no}:000",
         "name": bid_no, "org": "기관", "workflow_status": workflow,
         "status": status, "final_decision": decision}
        for bid_no, workflow, status, decision in states
    ]
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda limit=50, offset=0: {
        "items": items[offset:offset + limit]})
    monkeypatch.setattr(api_client, "get_analysis", lambda *args: {
        "workflow_status": "analyzing", "result": {"status": "RUNNING"}})
    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=20)
    app.run()
    assert not app.exception, app.exception

    expected = {
        "분석 중": {"ANALYZING", "RESUMED", "REANALYZING"},
        "참가 자격 확인 대기": {"HITL1"},
        "최종 검토 대기": {"HITL2"},
        "분석 완료": {"DONE"},
        "정밀 검토 진행 결정": {"PROCEED"},
        "최종 결정 보류": {"HOLD"},
        "제외 결정": {"EXCLUDED"},
        "조기 종료": {"EARLY"},
        "실패": {"FAILED"},
    }
    selector = next(field for field in app.selectbox if field.key == "analysis_status_filter")
    assert selector.options == ["전체", *expected]
    for label, bids in expected.items():
        selector.set_value(label).run()
        assert not app.exception, app.exception
        visible = {button.label for button in app.button
                   if (button.key or "").startswith("analysis_notice_name_")}
        assert visible == bids, label
        selector = next(field for field in app.selectbox if field.key == "analysis_status_filter")
