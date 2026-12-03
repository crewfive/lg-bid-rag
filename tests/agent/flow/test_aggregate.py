from datetime import date

from agent.agents.matcher.output import MatchDraft, MatchItem
from agent.flow.aggregate import aggregate_cases
from agent.sources.bid_results import FixtureBidResultSource
from tests.fixtures import BID_RESULTS


def test_empty_matches_give_zero_samples():
    h, c = aggregate_cases(MatchDraft(), [], org="기상청")
    assert h.sample_size == 0 and h.same_org is None and c.sample_size == 0 and c.avg_bidders is None


def test_counts_come_from_results_not_llm():
    rows = FixtureBidResultSource(BID_RESULTS).search(before=date(2027, 1, 1))
    m = MatchDraft(similar=[MatchItem(bid_no="R26BK01439676", why_similar="ISMP"),
                            MatchItem(bid_no="R26BK01547046", why_similar="ISMP"),
                            MatchItem(bid_no="R99BK99999999", why_similar="없는 공고")])
    h, c = aggregate_cases(m, rows, org="한국장학재단")
    assert c.sample_size == 2 and c.avg_bidders == 2.5
    assert h.similar_projects.win_count == 2 and h.similar_projects.bid_count == 2
    assert "삼성에스디에스" in c.top_competitors


def test_incumbent_from_predecessor():
    rows = FixtureBidResultSource(BID_RESULTS).search(before=date(2027, 1, 1))
    m = MatchDraft(predecessor=MatchItem(bid_no="R25BK00900001", why_similar="직전 유지관리"))
    h, c = aggregate_cases(m, rows, org="해양수산과학기술진흥원")
    assert c.incumbent.name == "에스케이" and c.incumbent.is_us is False


def test_same_org_counts_reannouncements_once(monkeypatch):
    import agent.flow.aggregate as agg
    from agent.sources.bid_results import BidResult

    def row(no, winner=None):
        return BidResult(bid_no=no, name=no, org="법무부", posted_at=date(2025, 1, 1), contract="경쟁",
                         outcome="낙찰" if winner else "유찰", winner=winner)

    monkeypatch.setattr(agg, "leak_fields", lambda: {("A1", "notice"): {"business_group_id": "G"},
                                                     ("A2", "notice"): {"business_group_id": "G"}})
    h, _ = aggregate_cases(MatchDraft(), [row("A1"), row("A2", "엘지씨엔에스"), row("B1")], org="법무부")
    assert (h.same_org.notice_count, h.same_org.bid_count, h.same_org.win_count) == (2, 1, 1)
