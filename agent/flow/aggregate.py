"""유사 사례 집계 (설계 3-1 ⑩). Agent가 고른 공고번호로 개찰결과 원본에서 숫자를 계산한다."""

from __future__ import annotations

from collections import Counter, defaultdict

from agent.agents.matcher.output import MatchDraft
from contracts.schemas import Competition, CountPair, History, Incumbent, SimilarProjects
from agent.knowledge.leakage import leak_fields
from agent.sources.bid_results import US, BidResult


def _participated(r: BidResult) -> bool:
    return r.winner == US or any(b.name == US for b in r.bidders)  # 명단이 없어도 낙찰했으면 응찰한 것


def _by_group(rows: list[BidResult]) -> list[list[BidResult]]:
    """재공고는 같은 사업이라 한 건으로 센다(business_group_id, 누출 방지 표). 표에 없으면 공고 하나가 한 사업."""
    fields, groups = leak_fields(), defaultdict(list)
    for r in rows:
        m = fields.get((r.bid_no, "notice")) or fields.get((r.bid_no, "result"))
        groups[(m or {}).get("business_group_id") or r.bid_no].append(r)
    return list(groups.values())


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
    org_projects = _by_group(same_org)
    if not similar and incumbent is None and not same_org:
        return History(), competition

    history = History(
        sample_size=len(similar),
        same_org=CountPair(  # 사업 단위(재공고 묶음)로 센다
            bid_count=sum(any(map(_participated, g)) for g in org_projects),
            win_count=sum(any(r.winner == US for r in g) for g in org_projects),
            notice_count=len(org_projects),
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
