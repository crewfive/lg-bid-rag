"""The collection pipeline keeps its original notice response contract."""

from types import SimpleNamespace

from app.schemas import Notice
from app.services import collector


def test_collector_models_ignore_raw_pagination_metadata(monkeypatch):
    raw = {"response": {"body": {
        "items": [{"bidNtceNo": "TEST-001", "bidNtceOrd": "000", "bidNtceNm": "Test"}],
        "totalCount": 2578, "pageNo": 2, "numOfRows": 20,
    }}}
    monkeypatch.setattr(collector, "collect_real_notices", lambda **_kwargs: raw)
    monkeypatch.setattr(
        collector, "convert_to_notice",
        lambda item: Notice(bid_no=item["bidNtceNo"], bid_order=item["bidNtceOrd"],
                            title=item["bidNtceNm"], agency="Test agency"),
    )

    notices = collector.collect_real_notice_models("202610010000", "202610072359", 2, 20)
    assert isinstance(notices, list)
    assert len(notices) == 1
    assert notices[0].bid_no == "TEST-001"


def test_pipeline_response_keeps_count_and_items(monkeypatch):
    from app import main as app_main

    notice = Notice(bid_no="TEST-001", bid_order="000", title="Test", agency="Test agency")
    monkeypatch.setattr(
        app_main, "collect_real_notice_models",
        lambda **_kwargs: [notice],
    )
    monkeypatch.setattr(
        app_main, "prepare_real_notice",
        lambda _notice: SimpleNamespace(model_dump=lambda: {"notice": {"bid_no": "TEST-001"},
                                                            "agent_required": True}),
    )

    response = app_main.run_real_pipeline("202610010000", "202610072359", 2, 20)
    assert response["count"] == 1
    assert response["items"] == [{"notice": {"bid_no": "TEST-001"}, "agent_required": True}]
    assert set(response) == {"count", "items"}
