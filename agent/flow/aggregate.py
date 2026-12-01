"""유사 사례 집계 (설계 3-1 ⑩). Agent가 고른 공고번호로 개찰결과 원본에서 숫자를 계산한다."""

from __future__ import annotations

from collections import Counter

from agent.agents.matcher.output import MatchDraft
from contracts.schemas import Competition, CountPair, History, Incumbent, SimilarProjects
from agent.sources.bid_results import US, BidResult


def _participated(r: BidResult) -> bool:
    return r.winner == US or any(b.name == US for b in r.bidders)  # 명단이 없어도 낙찰했으면 응찰한 것


def aggregate_cases(matches: MatchDraft, results: list[BidResult], *, org: str) -> tuple[History, Competition]:
    by_no = {r.bid_no: r for r in results}
    similar = [by_no[m.bid_no] for m in matches.similar if m.bid_no in by_no]  # 없는 공고번호는 버림
    pred = by_no.get(matches.predecessor.bid_no) if matches.predecessor else None

    incumbent = (
        Incumbent(name=pred.winner, is_us=pred.winner == US, prev_bid_no=pred.bid_no)
        if pred and pred.winner
        else None
    )

    with_bidders = [r for r in similar if r.bidders]
    competitors = Counter(b.name for r in with_bidders for b in r.bidders if b.name != US)
    competition = Competition(
        sample_size=len(with_bidders),
        avg_bidders=round(sum(len(r.bidders) for r in with_bidders) / len(with_bidders), 1) if with_bidders else None,
        incumbent=incumbent,
        top_competitors=[n for n, _ in competitors.most_common(3)] if with_bidders else None,
        basis=f"유사 공고 {len(with_bidders)}건" if with_bidders else None,
    )
    same_org = [r for r in results if r.org == org]  # Agent 선택과 무관하게 코드가 센다
    if not similar and incumbent is None and not same_org:
        return History(), competition

    history = History(
        sample_size=len(similar),
        same_org=CountPair(
            bid_count=sum(_participated(r) for r in same_org),
            win_count=sum(r.winner == US for r in same_org),
            notice_count=len(same_org),
        ) if same_org else None,
        similar_projects=SimilarProjects(
            bid_count=sum(_participated(r) for r in similar),
            win_count=sum(r.winner == US for r in similar),
            notice_count=len(similar),
            label=f"{similar[0].name} 외 {len(similar) - 1}건" if similar else None,
        ),
        basis=f"개찰결과 {len(similar) + len(same_org)}건 (동일 기관 {len(same_org)}건, 유사 공고 {len(similar)}건)",
    )
    return history, competition
