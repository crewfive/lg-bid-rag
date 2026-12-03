import asyncio

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from agent.mock import MockBidReviewAgent
from agent.service import GraphBidReviewAgent
from app.api_tags import OPENAPI_TAGS, TAG_BATCH, TAG_DECISION, TAG_DEV, TAG_MVP, TAG_SYSTEM, TAG_TEST
from app.main import app
from app.routers import agent_workflow
from app.services.agent_runtime import get_agent
from tests.app.test_agent_bridge import prepared
from app.services.agent_bridge import new_request_id, notice_id_for
from tests.fakes import fake_for
from agent.sources.bid_results import FixtureBidResultSource
from tests.fixtures import BID_RESULTS, FixtureDocumentSource, load_fixture_request


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use_fake(fixture_id):
    app.dependency_overrides[get_agent] = lambda: GraphBidReviewAgent(
        runner=fake_for(fixture_id), doc_source=FixtureDocumentSource(), bid_source=FixtureBidResultSource(BID_RESULTS))


def kimst(client=None) -> tuple[str, str]:
    notice = load_fixture_request("fx_kimst_maint").notice
    return notice.bid_no, notice.bid_ord


def start_kimst() -> None:
    """더미 공고를 실제 분석 시작 경로(_start_analysis)로 돌린다. 현재 get_agent 오버라이드를 쓴다."""
    request = load_fixture_request("fx_kimst_maint")
    request = request.model_copy(update={
        "request_id": new_request_id("analyze"),
        "notice_id": notice_id_for(request.notice.bid_no, request.notice.bid_ord),
    })
    bg = BackgroundTasks()
    agent_workflow._start_analysis(request, bg, app.dependency_overrides[get_agent](),
                                   business_id=request.notice.biz_no, source="g2b")
    asyncio.run(bg())


def report(client, bid_no, bid_order):
    return client.get(f"/analysis/notices/{bid_no}", params={"bid_order": bid_order}).json()


def test_mvp_flow_analyze_review_report(client):
    use_fake("fx_kimst_maint")
    bid_no, bid_order = kimst(client)

    start_kimst()
    body = report(client, bid_no, bid_order)
    assert body["workflow_status"] == "human_review_required"
    assert body["result"]["status"] == "WAITING_HUMAN"

    # 판정을 보내면 바로 재개된다
    r = client.post(f"/analysis/notices/{bid_no}/human-review", params={"bid_order": bid_order},
                    json={"decision": "continue", "reason": "공고서 p.4 확인", "reviewer": "홍길동"})
    assert r.json()["next_action"] == "resume"
    body = report(client, bid_no, bid_order)
    assert body["workflow_status"] == "completed"
    assert body["result"]["status"] == "DONE"
    assert body["result"]["eligibility"]["human_review"]["reviewer"] == "홍길동"
    assert body["human_review"]["decision"] == "continue"

    items = client.get("/analysis/notices").json()["items"]
    row = next(i for i in items if i["bid_no"] == bid_no)
    assert row["status"] == "DONE" and row["ai_opinion"] and row["name"]
    assert row["score"] == body["result"]["fit_summary"]["score"] is not None


def test_hold_keeps_waiting_and_exclude_ends(client):
    use_fake("fx_kimst_maint")
    bid_no, bid_order = kimst(client)
    start_kimst()
    url = f"/analysis/notices/{bid_no}/human-review"

    r = client.post(url, params={"bid_order": bid_order}, json={"decision": "hold", "reason": "기관 문의 중"})
    assert r.json()["next_action"] == "wait"
    assert report(client, bid_no, bid_order)["result"]["status"] == "WAITING_HUMAN"

    r = client.post(url, params={"bid_order": bid_order}, json={"decision": "exclude", "reason": "중기간경쟁제품 지정"})
    assert r.json()["next_action"] == "stop"
    body = report(client, bid_no, bid_order)
    assert body["result"]["status"] == "EARLY_EXIT" and body["workflow_status"] == "stopped"


def test_human_review_requires_waiting_human(client):
    app.dependency_overrides[get_agent] = MockBidReviewAgent
    start_kimst()  # Mock은 DONE을 돌려줌
    bid_no, bid_order = kimst(client)
    r = client.post(f"/analysis/notices/{bid_no}/human-review", params={"bid_order": bid_order},
                    json={"decision": "continue", "reason": "x"})
    assert r.status_code == 409


def test_decision_saves_decider_and_reanalyze(client):
    app.dependency_overrides[get_agent] = MockBidReviewAgent
    start_kimst()
    bid_no, bid_order = kimst(client)

    r = client.post(f"/decision/notices/{bid_no}", params={"bid_order": bid_order},
                    json={"decision": "proceed", "reason": "AI 분야 적합", "decided_by": "김팀장"})
    assert r.status_code == 200 and r.json()["decided_by"] == "김팀장"
    saved = report(client, bid_no, bid_order)["final_decision"]
    assert saved["decided_by"] == "김팀장" and saved["reason"] == "AI 분야 적합" and saved["decided_at"]
    assert client.post(f"/decision/notices/{bid_no}", params={"bid_order": bid_order},
                       json={"decision": "proceed", "reason": "x"}).status_code == 422  # 결정자 이름 필수

    r = client.post(f"/decision/notices/{bid_no}/reanalyze", params={"bid_order": bid_order},
                    json={"from_stage": "FITNESS", "reason": "실적 범위 확인"})
    assert r.status_code == 202
    assert report(client, bid_no, bid_order)["workflow_status"] == "completed"


def test_real_notice_analyze_builds_request_from_pipeline(client, monkeypatch):
    p = prepared()
    monkeypatch.setattr(agent_workflow, "collect_real_notice_by_bid_no", lambda bid_no: p.notice)
    monkeypatch.setattr(agent_workflow, "prepare_real_notice", lambda notice: p)
    monkeypatch.setattr(agent_workflow, "trace_business_chain",
                        lambda notice: {"business_id": "R26BK00000001", "resolved": True, "chain": ["R26BK00000001"]})
    monkeypatch.setattr(agent_workflow, "get_bid_license_limits", lambda **kw: [])
    app.dependency_overrides[get_agent] = MockBidReviewAgent

    r = client.post("/analysis/notices/R26BK00000001")
    assert r.status_code == 202 and r.json()["result_key"] == "R26BK00000001:000"
    body = client.get("/analysis/notices/R26BK00000001").json()
    assert body["result"]["status"] == "DONE"
    assert body["business_id"] == "R26BK00000001"


def test_real_notice_excluded_by_rule_filter(client, monkeypatch):
    p = prepared().model_copy(update={"agent_required": False})
    monkeypatch.setattr(agent_workflow, "collect_real_notice_by_bid_no", lambda bid_no: p.notice)
    monkeypatch.setattr(agent_workflow, "prepare_real_notice", lambda notice: p)
    assert client.post("/analysis/notices/R26BK00000001").status_code == 409


def test_missing_g2b_key_returns_503(client, monkeypatch):
    def no_key(bid_no):
        raise RuntimeError("G2B_API_KEY가 .env에 설정되어 있지 않습니다.")

    monkeypatch.setattr(agent_workflow, "collect_real_notice_by_bid_no", no_key)
    assert client.post("/analysis/notices/R26BK00000001").status_code == 503


PREFIX_BY_TAG = {
    TAG_MVP: "/analysis",
    TAG_BATCH: "/batch",
    TAG_DECISION: "/decision",
    TAG_DEV: "/dev",
    TAG_TEST: "/test",
    TAG_SYSTEM: "/health",
}


def test_swagger_groups_match_path_prefix_and_every_api_has_a_name():
    spec = app.openapi()
    assert [t["name"] for t in spec["tags"]] == [t["name"] for t in OPENAPI_TAGS]
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            assert op.get("summary"), f"{method.upper()} {path}: 이름(summary) 없음"
            assert len(op.get("tags", [])) == 1, f"{method.upper()} {path}: 묶음이 하나가 아님"
            assert path.startswith(PREFIX_BY_TAG[op["tags"][0]]), f"{method.upper()} {path}: 묶음과 경로 불일치"
