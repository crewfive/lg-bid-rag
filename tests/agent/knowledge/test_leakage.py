"""기존 사례 누출 방지 = rag/common 규칙 (사업 그룹 + known_at < 대상 게시일)."""

from datetime import datetime, timedelta, timezone

from agent.knowledge.leakage import filter_eligibility_cases, filter_project_cases, leak_fields, target_filters
from agent.knowledge.loader import get_knowledge
from contracts.schemas import Mode

KST = timezone(timedelta(hours=9))
FORECAST = dict(bid_no="R26BK01353779", posted_at=datetime(2026, 2, 24, tzinfo=KST))  # 예보시스템, BG005


def _known(bid_no, kind="notice"):
    return leak_fields()[(bid_no, kind)]["known_at"]


def test_every_knowledge_case_has_leak_fields():
    k = get_knowledge()
    assert all((c.bid_no, "notice") in leak_fields() for c in k.eligibility_cases)


def test_target_filters_use_common_group():
    f = target_filters(mode=Mode.EVALUATION, **FORECAST)
    assert f == {"mode": "EVALUATION", "target_posted_at": 20260224, "target_business_group_id": "BG005"}
    assert "target_business_group_id" not in target_filters(mode=Mode.OPERATION, bid_no="R00없음", posted_at=FORECAST["posted_at"])


def test_evaluation_mode_removes_same_group_and_later_cases():
    k = get_knowledge()
    out = filter_eligibility_cases(k.eligibility_cases, mode=Mode.EVALUATION, **FORECAST)
    groups = {leak_fields()[(c.bid_no, "notice")]["business_group_id"] for c in out}
    assert "BG005" not in groups  # 예보시스템 3건 모두 제외
    assert out and all(_known(c.bid_no) < 20260224 for c in out)


def test_operation_mode_removes_only_later_cases():
    k = get_knowledge()
    out = filter_eligibility_cases(k.eligibility_cases, mode=Mode.OPERATION, **FORECAST)
    later = [c for c in k.eligibility_cases if _known(c.bid_no) >= 20260224]
    assert later and len(out) == len(k.eligibility_cases) - len(later)


def test_project_cases_use_result_date_and_group():
    k = get_knowledge()
    out = filter_project_cases(k.project_cases, mode=Mode.EVALUATION, **FORECAST)
    assert "2026년 예보시스템 개선" not in {p.name for p in out}
    late = datetime(2027, 1, 1, tzinfo=KST)
    assert len(filter_project_cases(k.project_cases, mode=Mode.OPERATION, bid_no="R00없음", posted_at=late)) == len(k.project_cases)


def test_unknown_target_in_evaluation_keeps_date_rule():
    k = get_knowledge()
    out = filter_eligibility_cases(k.eligibility_cases, mode=Mode.EVALUATION, bid_no="R26BK01700001",
                                   posted_at=datetime(2026, 2, 24, tzinfo=KST))
    assert out and all(_known(c.bid_no) < 20260224 for c in out)


def test_bid_results_leakage():
    from datetime import date

    from agent.knowledge.leakage import filter_bid_results
    from agent.sources.bid_results import BidResult

    def row(no, opened):
        return BidResult(bid_no=no, name="", org="", posted_at=date(2025, 1, 1), opened_at=opened, contract="", outcome="")

    rows = [row("R26BK01284664", date(2026, 2, 10)),  # 같은 사업(BG005)
            row("R25BK00727391", date(2025, 4, 1)),  # 다른 사업(BG041)
            row("R00표에없음", date(2025, 4, 1)),  # 사업 그룹 모름
            row("R25BK00727391", date(2026, 2, 24))]  # 대상 게시일에 개찰 → 아직 모름
    ev = filter_bid_results(rows, mode=Mode.EVALUATION, **FORECAST)
    op = filter_bid_results(rows, mode=Mode.OPERATION, **FORECAST)
    assert ev == [rows[1]]
    assert op == rows[:3]
