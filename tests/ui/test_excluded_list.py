"""제외 목록은 모의 GET 응답만 사용하며 저장 API를 호출하지 않는다."""

import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
import api_client  # noqa: E402


def notice(bid_no, workflow="stopped", order="000"):
    return {"bid_no": bid_no, "bid_order": order, "name": f"공고 {bid_no}",
            "org": "발주기관", "workflow_status": workflow, "updated_at": "2026-10-18 10:00:00"}


def detail(workflow="stopped", review=None, final=None):
    return {"workflow_status": workflow, "final_decision": final,
            "human_review": {"decision": "exclude", "reason": "저장된 담당자 사유"} if review else None,
            "result": {"status": "EARLY_EXIT", "eligibility": {
                "overall": "INELIGIBLE", "early_exit_reason": "저장된 자격 사유",
                "human_review": {"verdict": "INELIGIBLE"} if review else None,
            }}}


def excluded_app(monkeypatch, items, details):
    calls = {"offsets": [], "details": []}

    def listing(limit=50, offset=0):
        calls["offsets"].append(offset)
        return {"items": items[offset:offset + limit]}

    def read_detail(bid_no, bid_order):
        calls["details"].append((bid_no, bid_order))
        return details[(bid_no, bid_order)]

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", listing)
    monkeypatch.setattr(api_client, "get_analysis", read_detail)
    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=15)
    app.session_state["page"] = "excluded_list"
    return app, calls


def test_excluded_list_reads_all_pages_and_uses_current_detail(monkeypatch):
    items = [notice(f"OTHER-{i}", "completed") for i in range(50)] + [
        notice("AUTO"), notice("HITL1"), notice("HITL2", "final_excluded"),
        notice("STALE"), notice("AUTO"), notice("PAST", "reanalyzing"),
    ]
    details = {
        ("AUTO", "000"): detail(),
        ("HITL1", "000"): detail(review=True),
        ("HITL2", "000"): detail("final_excluded", final={"decision": "exclude"}),
        ("STALE", "000"): detail(final={"decision": "exclude"}),
    }
    app, calls = excluded_app(monkeypatch, items, details)
    app.run()
    assert not app.exception, app.exception
    assert calls["offsets"] == [0, 50]
    assert calls["details"] == list(details)
    assert {(metric.label, metric.value) for metric in app.metric} >= {
        ("전체 제외", "3"), ("자격 미충족", "1"), ("담당자 제외", "2")}
    assert any("1건은 목록에서 제외" in warning.value for warning in app.warning)
    rendered = "\n".join(markdown.value for markdown in app.markdown)
    names = {button.label for button in app.button if (button.key or "").startswith("excluded_notice_name_")}
    assert {"공고 AUTO", "공고 HITL1", "공고 HITL2"} <= names
    assert "공고 STALE" not in names and "공고 PAST" not in names
    assert "최근 갱신 시각" in rendered
    assert any(button.key.startswith("excluded_notice_name_") for button in app.button if button.key)
    assert 'class="excluded-list-text"' in rendered
    assert 'class="ui-chip excluded-type-eligibility"' in rendered
    assert 'class="ui-chip excluded-type-hitl-one"' in rendered
    assert 'class="ui-chip excluded-type-hitl-two"' in rendered
    assert not any(button.label == "← 목록으로" for button in app.button)


@pytest.mark.parametrize("updated_at,expected", [
    ("2026-10-17 19:35:03", "2026-10-18 04:35:03"),
    ("2026-10-17T19:35:03+00:00", "2026-10-18 04:35:03"),
    ("2026-10-18T04:35:03+09:00", "2026-10-18 04:35:03"),
    ("invalid-date", "invalid-date"),
    (None, "-"),
])
def test_excluded_updated_at_converts_utc_only_on_list(monkeypatch, updated_at, expected):
    item = notice("TIME")
    item["updated_at"] = updated_at
    app, _ = excluded_app(monkeypatch, [item], {("TIME", "000"): detail()})
    app.run()
    assert not app.exception, app.exception
    rendered = "\n".join(markdown.value for markdown in app.markdown)
    assert f'class="excluded-list-text">{expected}</div>' in rendered


def test_excluded_list_pages_after_filter_and_resets_on_search(monkeypatch):
    items = [notice(f"AUTO-{i:02d}") for i in range(11)]
    details = {(item["bid_no"], "000"): detail() for item in items}
    app, _ = excluded_app(monkeypatch, items, details)
    app.run()
    assert not app.exception, app.exception
    assert app.session_state["excluded_page"] == 1
    assert any(button.label == "〈" and button.disabled for button in app.button)
    assert any("1 / 2 페이지" in markdown.value for markdown in app.markdown)
    next(button for button in app.button if button.label == "〉").click().run()
    assert not app.exception, app.exception
    assert app.session_state["excluded_page"] == 2
    assert any(button.label == "〉" and button.disabled for button in app.button)
    assert any("2 / 2 페이지" in markdown.value for markdown in app.markdown)
    next(field for field in app.text_input if field.key == "excluded_search").set_value("AUTO-00").run()
    assert not app.exception, app.exception
    assert app.session_state["excluded_page"] == 1
    assert any("전체 제외" == metric.label and metric.value == "11" for metric in app.metric)
    assert not any(button.label == "〉" for button in app.button)
    next(field for field in app.selectbox if field.key == "excluded_type_filter").set_value("HITL ②").run()
    assert not app.exception, app.exception
    assert app.session_state["excluded_page"] == 1
    assert any("표시할 제외 공고가 없습니다" in message.value for message in app.info)


def test_excluded_sidebar_navigation_keeps_analysis_list(monkeypatch):
    app, _ = excluded_app(monkeypatch, [], {})
    app.session_state["page"] = "analysis_list"
    app.run()
    assert not app.exception, app.exception
    next(button for button in app.button if button.label == "제외 공고 목록").click().run()
    assert not app.exception, app.exception
    assert app.session_state["page"] == "excluded_list"
    next(button for button in app.button if button.label == "공고 분석 목록").click().run()
    assert not app.exception, app.exception
    assert app.session_state["page"] == "analysis_list"


@pytest.mark.parametrize("kind,expected_reason", [
    ("eligibility", "저장된 자격 사유"),
    ("human", "저장된 담당자 사유"),
    ("final", "저장된 최종 사유"),
])
def test_excluded_detail_uses_bid_and_order_and_returns_to_filtered_list(monkeypatch, kind, expected_reason):
    workflow = "final_excluded" if kind == "final" else "stopped"
    final = {"decision": "exclude", "reason": "저장된 최종 사유"} if kind == "final" else None
    bids = [notice(f"OTHER-{index}", workflow=workflow, order="000") for index in range(10)]
    target = notice("TARGET", workflow=workflow, order="003")
    bids.append(target)
    details = {
        (item["bid_no"], item["bid_order"]): detail(workflow=workflow, review=kind == "human", final=final)
        for item in bids
    }
    app, calls = excluded_app(monkeypatch, bids, details)
    app.run()
    assert not app.exception, app.exception

    next(field for field in app.text_input if field.key == "excluded_search").set_value("공고").run()
    assert not app.exception, app.exception
    selected_filter = {"eligibility": "자격 미충족", "human": "HITL ①", "final": "HITL ②"}[kind]
    next(field for field in app.selectbox if field.key == "excluded_type_filter").set_value(selected_filter).run()
    assert not app.exception, app.exception
    app.session_state["excluded_page"] = 2
    app.run()
    assert not app.exception, app.exception
    next(button for button in app.button if button.key == "excluded_notice_name_0_None").click().run()
    assert not app.exception, app.exception
    assert app.session_state["page"] == "detail"
    assert app.session_state["selected_bid"] == "TARGET"
    assert app.session_state["selected_bid_order"] == "003"
    assert calls["details"][-1] == ("TARGET", "003")
    assert any(expected_reason in element.value for element in [*app.warning, *app.markdown, *app.text])

    next(button for button in app.button if button.label == "← 목록으로").click().run()
    assert not app.exception, app.exception
    assert app.session_state["page"] == "excluded_list"
    assert app.session_state["excluded_page"] == 2
    assert app.session_state["excluded_search"] == "공고"
    assert app.session_state["excluded_type_filter"] == selected_filter


def test_analysis_detail_still_returns_to_analysis_list(monkeypatch):
    item = notice("ANALYSIS", order="002")
    app, calls = excluded_app(monkeypatch, [item], {("ANALYSIS", "002"): detail()})
    app.session_state["page"] = "analysis_list"
    app.run()
    assert not app.exception, app.exception

    next(button for button in app.button if (button.key or "").startswith("analysis_notice_name_")).click().run()
    assert not app.exception, app.exception
    assert app.session_state["selected_bid_order"] == "002"
    assert calls["details"][-1] == ("ANALYSIS", "002")

    next(button for button in app.button if button.label == "← 목록으로").click().run()
    assert not app.exception, app.exception
    assert app.session_state["page"] == "analysis_list"
