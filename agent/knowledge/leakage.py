"""사례 누출 방지 (에이전트재설계.md '누출 방지 규칙').

- EVALUATION: 대상 공고와 같은 사업(같은 사업번호 묶음)의 사례를 모두 뺀다.
- OPERATION : 대상 공고 게시일 이후 사례만 뺀다. 게시일을 모르는 사례는 남긴다.
"""

from __future__ import annotations

from datetime import date, datetime

from agent.knowledge.models import EligibilityCase, Knowledge, ProjectCase
from contracts.schemas import Mode


def case_post_dates(knowledge: Knowledge) -> dict[str, date]:
    """기준표 '경과' 칸에서 공고번호별 게시일을 모은다."""
    out: dict[str, date] = {}
    for p in knowledge.project_cases:
        for line in p.history.split("→"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].startswith("R"):
                try:
                    out[parts[1]] = date.fromisoformat(parts[0])
                except ValueError:
                    continue
    return out


def _same_business_bid_nos(bid_no: str, knowledge_cases: list[ProjectCase]) -> set[str]:
    for p in knowledge_cases:
        if bid_no in p.bid_nos:
            return set(p.bid_nos)
    return {bid_no}


def filter_eligibility_cases(
    cases: list[EligibilityCase],
    *,
    mode: Mode,
    bid_no: str,
    posted_at: datetime,
    case_dates: dict[str, date],
    project_cases: list[ProjectCase] = (),
) -> list[EligibilityCase]:
    if mode is Mode.EVALUATION:
        # 대상 공고가 자격 사례 시트에 없더라도 기준표 '경과' 묶음으로 같은 사업을 찾는다
        same = _same_business_bid_nos(bid_no, list(project_cases)) | {bid_no}
        seqs = {c.biz_seq for c in cases if c.bid_no in same}
        return [c for c in cases if c.biz_seq not in seqs and c.bid_no not in same]
    cutoff = posted_at.date()
    return [c for c in cases if case_dates.get(c.bid_no, date.min) < cutoff]


def filter_project_cases(
    cases: list[ProjectCase], *, mode: Mode, bid_no: str, posted_at: datetime
) -> list[ProjectCase]:
    if mode is Mode.EVALUATION:
        same = _same_business_bid_nos(bid_no, cases)
        return [p for p in cases if not (same & set(p.bid_nos))]
    cutoff = posted_at.date()
    return [p for p in cases if p.first_posted is None or p.first_posted < cutoff]
