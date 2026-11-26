from datetime import date, datetime, timedelta, timezone

from agent.knowledge.leakage import (
    case_post_dates,
    filter_eligibility_cases,
    filter_project_cases,
)
from agent.knowledge.loader import get_knowledge
from contracts.schemas import Mode

KST = timezone(timedelta(hours=9))


def test_evaluation_mode_removes_all_notices_of_same_business():
    k = get_knowledge()
    out = filter_eligibility_cases(
        k.eligibility_cases, mode=Mode.EVALUATION, bid_no="R26BK01353779",
        posted_at=datetime(2026, 2, 24, tzinfo=KST), case_dates=case_post_dates(k),
    )
    assert not any(c.biz_seq == 5 for c in out)  # 예보시스템 3건 모두 제외
    assert len(out) == 31 - 3


def test_operation_mode_removes_only_later_cases():
    k = get_knowledge()
    out = filter_project_cases(
        k.project_cases, mode=Mode.OPERATION, bid_no="R26BK01353779",
        posted_at=datetime(2026, 2, 24, tzinfo=KST),
    )
    assert out and all(p.first_posted < date(2026, 2, 24) for p in out)


def test_evaluation_mode_removes_project_by_any_bid_no_in_chain():
    k = get_knowledge()
    out = filter_project_cases(
        k.project_cases, mode=Mode.EVALUATION, bid_no="R26BK01353779",
        posted_at=datetime(2026, 2, 24, tzinfo=KST),
    )
    assert "2026년 예보시스템 개선" not in {p.name for p in out}
    assert len(out) == 17


def test_operation_mode_eligibility_cases_before_post_date_only():
    k = get_knowledge()
    dates = case_post_dates(k)
    out = filter_eligibility_cases(
        k.eligibility_cases, mode=Mode.OPERATION, bid_no="R26BK01353779",
        posted_at=datetime(2026, 2, 24, tzinfo=KST), case_dates=dates,
    )
    assert all(dates.get(c.bid_no, date.min) < date(2026, 2, 24) for c in out)


def test_evaluation_mode_finds_same_business_via_project_history():
    # 대상(전자영장 수의 공고)이 자격 사례 시트에 없어도 기준표 '경과' 묶음으로 같은 사업 사례 제외
    k = get_knowledge()
    out = filter_eligibility_cases(
        k.eligibility_cases, mode=Mode.EVALUATION, bid_no="R26BK01345970",
        posted_at=datetime(2026, 2, 25, tzinfo=KST), case_dates=case_post_dates(k), project_cases=k.project_cases,
    )
    assert not any(c.biz_seq == 3 for c in out)
