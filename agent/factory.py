"""에이전트 구현체 생성. AGENT_MOCK=1이면 LLM 없이 고정 결과를 주는 Mock."""

from __future__ import annotations

from contracts.interface import BidReviewAgent

from agent.config import get_settings
from agent.sources.bid_results import BidResultSource
from agent.sources.documents import DocumentSource


def create_agent(
    doc_source: DocumentSource | None = None, bid_source: BidResultSource | None = None
) -> BidReviewAgent:
    """doc_source는 CrewBidReviewAgent에 필수다 (Mock 모드에서는 쓰지 않음). bid_source를 안 넘기면 dummy_data/bid_results.json을 쓴다."""
    if get_settings().use_mock:
        from agent.mock import MockBidReviewAgent

        return MockBidReviewAgent()
    from agent.service import CrewBidReviewAgent

    return CrewBidReviewAgent(doc_source=doc_source, bid_source=bid_source)
