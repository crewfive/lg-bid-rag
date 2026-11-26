"""GET 기반 분석 진행 표시와 POST 연결 오류 복구를 검증한다."""

import ast
import sys
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
import api_client  # noqa: E402


def _app(page="analysis_list"):
    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=15)
    app.session_state["page"] = page
    app.session_state["selected_bid"] = "TEST-RUN"
    app.session_state["selected_bid_order"] = "000"
    return app


@pytest.mark.parametrize("terminal,expected", [
    ("human_review_required", "참가 자격 확인 대기"),
    ("completed", "분석 완료"),
    ("failed", "실패"),
    ("stopped", "조기 종료"),
])
def test_list_running_to_terminal(monkeypatch, terminal, expected):
    state = {"workflow": "analyzing", "listed": "analyzing", "gets": 0}
    item = {"bid_no": "TEST-RUN", "bid_order": "000", "result_key": "TEST-RUN_000",
            "name": "테스트 공고", "org": "테스트 기관", "workflow_status": "analyzing",
            "stage": "ELIGIBILITY"}

    def listing(*_a, **_k):
        return {"items": [{**item, "workflow_status": state["listed"]}]}

    def detail(*_a):
        state["gets"] += 1
        state["listed"] = state["workflow"]
        return {"workflow_status": state["workflow"], "progress": {"stage": "FITNESS"},
                "result": None}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", listing)
    monkeypatch.setattr(api_client, "get_analysis", detail)
    app = _app()
    app.run()
    assert not app.exception, app.exception
    assert state["gets"] == 0  # 목록 GET 뒤 즉시 중복 상세 GET 없음
    assert "분석 진행 중..." in [x.value for x in app.caption]
    app.session_state["analysis_search"] = "테스트"
    state["workflow"] = terminal
    app.session_state["list_status_checked_TEST-RUN_000"] = -100
    app.run()
    assert not app.exception, app.exception
    assert state["gets"] == 1
    assert app.session_state["analysis_search"] == "테스트"
    assert expected in "\n".join(x.value for x in app.markdown)


def test_detail_running_to_done(monkeypatch):
    state = {"workflow": "analyzing", "gets": 0}

    def detail(*_a):
        state["gets"] += 1
        return {"workflow_status": state["workflow"],
                "progress": {"stage": "FITNESS", "message": "점수 계산"},
                "result": None}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis", detail)
    app = _app("detail")
    app.run()
    assert not app.exception, app.exception
    assert "분석 진행 중..." in [x.value for x in app.markdown]
    state["workflow"] = "completed"
    app.session_state["detail_status_checked_TEST-RUN_000"] = -100
    app.run()
    assert not app.exception, app.exception
    assert state["gets"] >= 2


def test_filtered_running_item_is_polled_once(monkeypatch):
    state = {"gets": 0}
    items = [
        {"bid_no": f"TEST-{index}", "bid_order": "000", "result_key": f"TEST-{index}_000",
         "name": f"공고 {index}", "org": "기관", "workflow_status": "analyzing"}
        for index in range(2)
    ]

    def detail(*_a):
        state["gets"] += 1
        return {"workflow_status": "analyzing", "progress": {"stage": "FITNESS"}}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": items})
    monkeypatch.setattr(api_client, "get_analysis", detail)
    app = _app()
    app.session_state["analysis_search"] = "공고 0"
    app.run()
    assert not app.exception, app.exception
    assert state["gets"] == 0
    for index in range(2):
        app.session_state[f"list_status_checked_TEST-{index}_000"] = -100
    app.run()
    assert not app.exception, app.exception
    assert state["gets"] == 2  # 표시 행과 숨은 행 각각 한 번
    assert app.session_state["analysis_search"] == "공고 0"


def test_connection_error_rechecks_saved_state_without_post_retry(monkeypatch):
    calls = {"post": 0, "get": 0}

    def post(*_a, **_k):
        calls["post"] += 1
        raise api_client.APIError("connection lost")

    def get(*_a):
        calls["get"] += 1
        return {"workflow_status": "analyzing", "result": None}

    monkeypatch.setattr(api_client, "start_analysis", post)
    monkeypatch.setattr(api_client, "get_analysis", get)
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    app = _app()
    app.session_state["collection_result"] = {"items": [{
        "notice": {"bid_no": "TEST-RUN", "bid_order": "000", "title": "테스트 공고"},
        "filter": {"decision": "pass"}, "agent_required": True,
    }]}
    app.run()
    assert not app.exception, app.exception
    assert not any(x.label == "분석 대상으로 선택" for x in app.checkbox)
    start = next(x for x in app.button if x.label == "분석 시작 (1건)")
    assert not start.disabled
    start.click().run()
    assert not app.exception, app.exception
    assert calls == {"post": 1, "get": 1}
    assert app.session_state["analysis_start_results"][0]["message"] == "저장 상태 확인됨 · 분석 중"
    assert any("분석 요청 처리가 종료되었습니다" in x.value for x in app.info)
    assert not any(x.label == "저장 상태 다시 조회" for x in app.button)


def test_connection_error_and_get_unavailable(monkeypatch):
    calls = {"post": 0, "get": 0}

    def post(*_a, **_k):
        calls["post"] += 1
        raise api_client.APIError("connection lost")

    def get(*_a):
        calls["get"] += 1
        raise api_client.APIError("connection lost")

    monkeypatch.setattr(api_client, "start_analysis", post)
    monkeypatch.setattr(api_client, "get_analysis", get)
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    app = _app()
    app.session_state["collection_result"] = {"items": [{
        "notice": {"bid_no": "TEST-RUN", "bid_order": "000", "title": "테스트 공고"},
        "filter": {"decision": "pass"}, "agent_required": True,
    }]}
    app.run()
    assert not any(x.label == "분석 대상으로 선택" for x in app.checkbox)
    start = next(x for x in app.button if x.label == "분석 시작 (1건)")
    assert not start.disabled
    start.click().run()
    assert not app.exception, app.exception
    assert calls == {"post": 1, "get": 1}
    assert app.session_state["analysis_start_results"][0]["unconfirmed"] is True
    assert any("1건은 요청 접수 여부를 확인하지 못했습니다" in x.value for x in app.caption)
    assert not any(x.label == "저장 상태 다시 조회" for x in app.button)
    assert not any("요청 실패" in x.value for x in app.error)


def test_request_summary_and_analysis_list_navigation(monkeypatch):
    calls = {"list": 0, "post": []}

    def listing(**_kwargs):
        calls["list"] += 1
        return {"items": []}

    def post(bid_no, mode):
        calls["post"].append((bid_no, mode))
        if bid_no == "FAILED":
            raise api_client.APIError("요청 거절", status_code=400)
        return {"accepted": True, "workflow_status": "analyzing"}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", listing)
    monkeypatch.setattr(api_client, "start_analysis", post)
    app = _app()
    app.session_state["collection_settings"] = {"test": "retained"}
    app.session_state["collection_result"] = {"items": [
        {"notice": {"bid_no": bid_no, "bid_order": "000", "title": title},
         "filter": {"decision": "pass"}, "agent_required": True}
        for bid_no, title in [("OK", "성공 공고"), ("FAILED", "실패 공고")]
    ]}
    app.run()
    next(x for x in app.button if x.label == "분석 시작 (2건)").click().run()
    assert not app.exception, app.exception
    assert calls["post"] == [("OK", "OPERATION"), ("FAILED", "OPERATION")]
    assert any("실제 Agent 분석 상태" in x.value for x in app.info)
    assert any("분석 요청 실패가 확인된 공고 1건" in x.value for x in app.error)
    assert not any("실패 공고" in x.value or "요청 거절" in x.value for x in app.error)
    assert not any(x.label == "저장 상태 다시 조회" for x in app.button)
    listed_before = calls["list"]
    next(x for x in app.button if x.label == "공고 분석 목록으로 이동").click().run()
    assert not app.exception, app.exception
    assert calls["list"] > listed_before
    assert app.session_state["collection_result"] is None
    assert app.session_state["analysis_start_results"] == []
    assert app.session_state["collection_settings"] == {"test": "retained"}
    assert not any(x.label == "공고 분석 목록으로 이동" for x in app.button)
    assert any(x.label == "공고 수집" for x in app.button)


def test_analysis_request_running_locks_navigation(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    monkeypatch.setattr(api_client, "start_analysis", lambda *_a, **_k: pytest.fail("unexpected POST"))
    app = _app()
    app.session_state["collection_query"] = ("202610010000", "202610072359")
    app.session_state["collection_page"] = 2
    app.session_state["collection_result"] = {"items": [{
        "notice": {"bid_no": "RUNNING", "bid_order": "000", "title": "대기 공고"},
        "filter": {"decision": "pass"}, "agent_required": True,
    }]}
    app.session_state["analysis_start_running"] = True
    app.run()
    assert not app.exception, app.exception
    for label in ("분석 시작 (1건)", "이전 페이지", "다음 페이지"):
        assert next(x for x in app.button if x.label == label).disabled


def test_collection_action_row_has_short_copy_and_compact_pager(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    app = _app()
    app.session_state["collection_query"] = ("202610010000", "202610072359")
    app.session_state["collection_result"] = {"items": [{
        "notice": {"bid_no": "NEW", "bid_order": "000", "title": "신규 공고"},
        "filter": {"decision": "pass"}, "agent_required": True,
    }]}
    app.run()
    assert not app.exception, app.exception
    markdown = "\n".join(x.value for x in app.markdown)
    assert "신규 분석 대상 1건" in markdown
    assert "현재 페이지에서 분석 이력이 없는 공고만 분석합니다." in markdown
    assert "분석 시작 요청을 순차 전송합니다" not in markdown
    assert 'class="collection-action-divider"' in markdown
    assert "현재 1페이지" in markdown
    assert any(x.label == "분석 시작 (1건)" for x in app.button)


def test_collection_controls_share_one_streamlit_parent():
    tree = ast.parse((ROOT / "ui/app.py").read_text(encoding="utf-8"))
    parent = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.With)
        and any(
            isinstance(item.context_expr, ast.Call)
            and any(keyword.arg == "key" and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value == "collection_controls"
                    for keyword in item.context_expr.keywords)
            for item in node.items
        )
    )
    child_source = ast.get_source_segment((ROOT / "ui/app.py").read_text(encoding="utf-8"), parent)
    assert 'key="collection_action_row"' in child_source
    assert 'key="collection_analyze_button"' in child_source
    assert 'class="collection-action-divider"' in child_source
    assert 'key="collection_pagination"' in child_source
    assert 'key="collection_previous_page"' in child_source
    assert 'key="collection_next_page"' in child_source


def test_auto_targets_filter_deduplicate_history_and_start_sequentially(monkeypatch):
    posted = []
    history = [
        {"bid_no": f"OLD-{index}", "bid_order": "000", "result_key": f"OLD-{index}:000"}
        for index in range(50)
    ] + [{"bid_no": "SAME", "bid_order": "001", "result_key": "SAME:001",
          "workflow_status": "failed"}]

    def listing(limit=50, offset=0):
        return {"items": history[offset:offset + limit]}

    def post(bid_no, mode):
        posted.append((bid_no, mode))
        return {"accepted": True, "result_key": f"{bid_no}:000", "workflow_status": "analyzing"}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", listing)
    monkeypatch.setattr(api_client, "start_analysis", post)
    app = _app()
    app.session_state["collection_result"] = {"items": [
        {"notice": {"bid_no": bid_no, "bid_order": bid_order, "title": bid_no},
         "filter": {"decision": decision}, "agent_required": required}
        for bid_no, bid_order, decision, required in [
            ("SAME", "000", "pass", True),
            ("SAME", "001", "pass", True),  # Existing history on another order.
            ("EXCLUDED", "000", "excluded", True),
            ("NOT-REQUIRED", "000", "pass", False),
            ("NEW", "000", "pass", True),
            ("NEW", "000", "pass", True),  # Duplicate within the collected page.
        ]
    ]}
    app.run()
    assert not app.exception, app.exception
    assert not any(x.label == "분석 대상으로 선택" for x in app.checkbox)
    start = next(x for x in app.button if x.label == "분석 시작 (2건)")
    assert not start.disabled
    start.click().run()
    assert not app.exception, app.exception
    assert posted == [("SAME", "OPERATION"), ("NEW", "OPERATION")]


def test_auto_targets_zero_disables_start(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": [
        {"bid_no": "EXISTING", "bid_order": "000", "result_key": "EXISTING:000",
         "workflow_status": "human_review_required"}
    ]})
    monkeypatch.setattr(api_client, "start_analysis", lambda *_a, **_k: pytest.fail("분석 요청 금지"))
    app = _app()
    app.session_state["collection_result"] = {"items": [
        {"notice": {"bid_no": "EXISTING", "bid_order": "000", "title": "기존 공고"},
         "filter": {"decision": "pass"}, "agent_required": True},
        {"notice": {"bid_no": "EXCLUDED", "bid_order": "000", "title": "제외 공고"},
         "filter": {"decision": "excluded"}, "agent_required": False},
    ]}
    app.run()
    assert not app.exception, app.exception
    assert next(x for x in app.button if x.label == "분석 시작 (0건)").disabled


def test_collection_last_page_button_shows_current_page_only(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    app = _app()
    app.session_state["collection_query"] = ("202610010000", "202610072359")
    app.session_state["collection_page"] = 129
    app.session_state["collection_result"] = {
        "count": 18, "items": [], "total_count": 2578, "page_no": 129, "page_size": 20,
    }
    app.run()
    assert not app.exception, app.exception
    assert any("현재 129페이지" in x.value for x in app.markdown)
    assert not any("전체 페이지 수" in x.value for x in app.markdown)
    assert next(x for x in app.button if x.label == "다음 페이지").disabled
    assert not next(x for x in app.button if x.label == "이전 페이지").disabled


def test_collection_missing_metadata_shows_current_page_only(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    app = _app()
    app.session_state["collection_query"] = ("202610010000", "202610072359")
    app.session_state["collection_page"] = 2
    app.session_state["collection_result"] = {"count": 20, "items": []}
    app.run()
    assert not app.exception, app.exception
    assert any("현재 2페이지" in x.value for x in app.markdown)
    assert not any("전체 페이지 수" in x.value for x in app.markdown)


def test_collection_table_has_only_title_and_three_filter_results(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": [
        {"bid_no": "OLD", "bid_order": "001", "result_key": "OLD:001",
         "workflow_status": "completed"}
    ]})
    app = _app()
    app.session_state["collection_result"] = {"items": [
        {"notice": {"bid_no": bid_no, "bid_order": bid_order, "title": title,
                    "agency": "숨길 기관", "amount": 100},
         "filter": {"decision": decision, "hard_exclusions": [{"reason": "숨길 사유"}] if decision == "excluded" else []},
         "agent_required": decision == "pass"}
        for bid_no, bid_order, title, decision in [
            ("NEW", "000", "신규 공고", "pass"),
            ("OLD", "001", "기존 공고", "pass"),
            ("EXCLUDED", "000", "제외 공고", "excluded"),
            ("NEW", "000", "신규 공고", "pass"),
        ]
    ]}
    app.run()
    assert not app.exception, app.exception
    table = next(x.value for x in app.markdown if 'class="collection-table"' in x.value)
    assert table.count('class="collection-table-row"') == 3
    assert table.count('role="columnheader"') == 2
    assert '<div role="columnheader">공고명</div><div role="columnheader">필터 결과</div>' in table
    assert 'class="collection-title">신규 공고</div>' in table
    assert 'class="collection-badge target">분석 대상</span>' in table
    assert 'class="collection-badge history">분석 이력 있음</span>' in table
    assert 'class="collection-badge excluded">자동 제외</span>' in table
    assert 'class="collection-reason"><div>숨길 사유</div></div>' in table
    assert table.count('class="collection-reason"') == 1
    metrics = {item.label: item.value for item in app.metric}
    assert metrics["현재 페이지 수집"] == "4"
    assert metrics["현재 페이지 신규 분석 대상"] == "1"
    assert metrics["현재 페이지 자동 제외"] == "1"
    assert not next(x for x in app.button if x.label == "분석 시작 (1건)").disabled
    assert "숨길 기관" not in table


def test_collection_history_failure_disables_start_without_mislabeling(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: (_ for _ in ()).throw(api_client.APIError("unavailable")))
    app = _app()
    app.session_state["collection_result"] = {"items": [{
        "notice": {"bid_no": "UNKNOWN", "bid_order": "000", "title": "이력 미확인 공고"},
        "filter": {"decision": "pass"}, "agent_required": True,
    }]}
    app.run()
    assert not app.exception, app.exception
    table = next(x.value for x in app.markdown if 'class="collection-table"' in x.value)
    assert 'class="collection-title">이력 미확인 공고</div>' in table
    assert 'class="collection-badge unknown">분석 이력 확인 불가</span>' in table
    assert 'class="collection-reason"' not in table
    assert next(x for x in app.button if x.label == "분석 시작 (0건)").disabled


def test_collection_page_move_keeps_query_and_locks_analysis_during_load(monkeypatch):
    requests = []

    def collect(**params):
        assert st.session_state.collection_running is True
        assert st.session_state.collection_requested_page == 3
        requests.append(params)
        return {"items": [{
            "notice": {"bid_no": "PAGE-3", "bid_order": "000", "title": "3페이지 공고"},
            "filter": {"decision": "pass"}, "agent_required": True,
        }]}

    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    monkeypatch.setattr(api_client, "run_collection_pipeline", collect)
    monkeypatch.setattr(api_client, "start_analysis", lambda *_a, **_k: pytest.fail("분석 요청 금지"))
    app = _app()
    app.session_state["collection_query"] = ("202610010000", "202610072359")
    app.session_state["collection_page"] = 2
    app.session_state["collection_result"] = {"items": [{
        "notice": {"bid_no": "PAGE-2", "bid_order": "000", "title": "2페이지 공고"},
        "filter": {"decision": "pass"}, "agent_required": True,
    }]}
    app.run()
    next(x for x in app.button if x.label == "다음 페이지").click().run()
    assert not app.exception, app.exception
    assert requests == [{"begin_dt": "202610010000", "end_dt": "202610072359",
                         "page_no": 3, "num_of_rows": 20}]
    assert app.session_state["collection_page"] == 3
    assert app.session_state["collection_running"] is False
    table = next(x.value for x in app.markdown if 'class="collection-table"' in x.value)
    assert 'class="collection-title">3페이지 공고</div>' in table
    assert 'class="collection-badge target">분석 대상</span>' in table
    assert next(x for x in app.button if x.label == "다음 페이지").disabled


def test_collection_renders_twenty_rows_and_only_exclusion_reasons(monkeypatch):
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "get_analysis_list", lambda **_k: {"items": []})
    app = _app()
    app.session_state["collection_result"] = {"items": [
        {"notice": {"bid_no": f"TEST-{index}", "bid_order": "000",
                    "title": f"긴 공고명 {index} " * 6},
         "filter": {"decision": "excluded" if index == 0 else "pass",
                    "hard_exclusions": [{"reason": "원문 <제외> 사유"}] if index == 0 else []},
         "agent_required": index != 0}
        for index in range(20)
    ]}
    app.run()
    assert not app.exception, app.exception
    table = next(x.value for x in app.markdown if 'class="collection-table"' in x.value)
    assert table.count('class="collection-table-row"') == 20
    assert table.count('class="collection-reason"') == 1
    assert "원문 &lt;제외&gt; 사유" in table
    assert "원문 <제외> 사유" not in table
    assert not app.dataframe
    assert not next(x for x in app.button if x.label == "분석 시작 (19건)").disabled
