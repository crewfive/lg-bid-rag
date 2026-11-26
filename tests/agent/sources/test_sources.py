from datetime import date

from agent.sources.bid_results import FixtureBidResultSource


def test_search_never_returns_on_or_after_cutoff():
    rows = FixtureBidResultSource().search(before=date(2026, 3, 1))
    assert rows and all(r.posted_at < date(2026, 3, 1) for r in rows)


def test_bid_results_built_from_history_column():
    rows = {r.bid_no: r for r in FixtureBidResultSource().search(before=date(2027, 1, 1))}
    kac = rows["R26BK01439676"]
    assert kac.winner == "엘지씨엔에스" and len(kac.bidders) == 3
    assert rows["R26BK01284664"].outcome == "유찰" and rows["R26BK01284664"].winner is None


def test_search_by_org_and_keywords():
    src = FixtureBidResultSource()
    rows = src.search(before=date(2027, 1, 1), org="기상청")
    assert rows and all(r.org == "기상청" for r in rows)
    rows = src.search(before=date(2027, 1, 1), keywords=["ISMP"])
    assert rows and all("ISMP" in r.name for r in rows)
