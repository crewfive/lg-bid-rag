"""테스트 공용 헬퍼: 샘플 JSON 로드, 가짜 Runner로 분석 실행."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from contracts.schemas import HumanReview, ScreenValue
from workflow.service import GraphBidReviewAgent
from agent.sources.bid_results import FixtureBidResultSource
from tests.fixtures import BID_RESULTS, FixtureDocumentSource, load_fixture_request
from tests.fakes import fake_for

SAMPLES = Path(__file__).parent / "samples"


def load(name: str) -> dict:
    """tests/samples/<name> (에이전트인터페이스_v1.md 예시 JSON)."""
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


def make_agent(runner) -> GraphBidReviewAgent:
    bid_source = FixtureBidResultSource(rows=[]) if runner.no_bid_results else FixtureBidResultSource(BID_RESULTS)
    return GraphBidReviewAgent(runner=runner, doc_source=FixtureDocumentSource(), bid_source=bid_source)


# 화면값과 공고서 본문이 일치하는 forecast (화면 대기업 '예' + 공고서 재발주 예외).
# (2026-10-17 이전에는 화면 '아니오'면 사람 확인으로 가서 이 설정이 필요했다. 지금은 공고서 우선이라 없어도 끝까지 간다.)
DONE_FID = "fx_forecast_reissue"
DONE_SCREEN = {"large_company_allowed": ScreenValue.YES}


def load_request(fid: str, screen: dict | None = None):
    req = load_fixture_request(fid)
    if screen:
        req = req.model_copy(update={"screen_values": req.screen_values.model_copy(update=screen)})
    return req


async def run(fid: str, screen: dict | None = None, **kw):
    """더미 공고 fid를 가짜 Runner로 analyze → (결과, runner, 진행 이벤트). screen으로 화면값을 바꿀 수 있다."""
    runner = fake_for(fid, **kw)
    events = []

    async def on_progress(e):
        events.append(e)

    res = await make_agent(runner).analyze(load_request(fid, screen), on_progress)
    return res, runner, events


async def run_done(**kw):
    return await run(DONE_FID, screen=DONE_SCREEN, **kw)


def review(verdict, reason="공고서 p.4 확인") -> HumanReview:
    return HumanReview(verdict=verdict, reason=reason, reviewer="홍길동", reviewed_at=datetime(2026, 10, 8, 11, 20))
