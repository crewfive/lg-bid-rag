"""실제 OpenAI로 fixture 5건을 끝까지 돌린다. 실행: uv run pytest -m llm -v -s (OPENAI_API_KEY 필요)."""

import os

import pytest

from contracts.schemas import ConditionItem, EvidenceSource, Match, Status
from workflow.service import GraphBidReviewAgent
from agent.sources.bid_results import FixtureBidResultSource
from tests.fixtures import BID_RESULTS, FixtureDocumentSource, load_fixture_request

pytestmark = [
    pytest.mark.llm,
    pytest.mark.skipif(not os.getenv("OPENAI_API_KEY"), reason="OPENAI_API_KEY 없음"),
]

EXPECTED = {
    "fx_forecast_reissue": Status.DONE,  # 화면 대기업 '아니오' vs 공고서 재발주 예외 → 공고서 우선
    "fx_edufine_pmo": Status.EARLY_EXIT,
    "fx_kosaf_ismp": Status.DONE,
    "fx_kimst_maint": Status.WAITING_HUMAN,
    "fx_patent_research": Status.DONE,
}


@pytest.mark.parametrize("fid", list(EXPECTED))
async def test_fixture_end_to_end(fid):
    res = await GraphBidReviewAgent(doc_source=FixtureDocumentSource(),
                               bid_source=FixtureBidResultSource(BID_RESULTS)).analyze(load_fixture_request(fid))
    print(f"\n[{fid}] {res.status} / {res.ai_opinion} / {res.reason_summary}")
    for c in res.eligibility.conditions:
        print(f"  - {c.item_label}: {c.verdict} ({c.match}, {c.signal_code}) {c.evidence.label if c.evidence else ''}")
    assert res.error is None, res.error
    assert res.status is EXPECTED[fid]
    lc = next(c for c in res.eligibility.conditions if c.item is ConditionItem.LARGE_COMPANY)
    if fid == "fx_forecast_reissue":
        assert lc.match is Match.DOC_PRIORITY
    if fid == "fx_kosaf_ismp":
        assert lc.evidence.source is EvidenceSource.RFP
