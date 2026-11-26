from datetime import datetime

import pytest

from app.schemas import FilterResult, Notice, PreparedNotice, ScreenFields
from app.services.agent_bridge import (
    KST,
    build_analyze_request,
    related_notice_from_record,
)
from contracts.schemas import Mode, NoticeKind, NoticeType, ScreenValue


def prepared(**notice_kw) -> PreparedNotice:
    screen_kw = notice_kw.pop("screen", {})
    notice = Notice(**{
        "bid_no": "R26BK00000001", "bid_order": "000", "title": "○○ AI 플랫폼 구축", "agency": "○○부",
        "notice_agency": "조달청", "amount": 3_000_000_000, "informatization": "예",
        "notice_kind": "등록공고", "notice_date": "2026-10-02 09:00:00", "deadline": "2026-10-16 10:00:00",
        "tech_eval_rate": "90", "price_eval_rate": "10", "detail_url": "https://g2b/1",
        "file_1_name": "입찰공고문.hwp", "file_1_url": "https://f/1",
        "file_2_name": "제안요청서.pdf", "file_2_url": "https://f/2",
        **notice_kw,
    })
    screen = ScreenFields(**{"large_company_allowed": "예", "middle_market_product": "아니오", **screen_kw})
    return PreparedNotice(notice=notice, screen=screen,
                          filter=FilterResult(decision="pass", flags=["CHECK_INFORMATIZATION_CONTEXT"]),
                          agent_required=True)


def test_maps_notice_screen_and_attachments():
    req = build_analyze_request(
        prepared(), request_id="r1", business_id="R26BK00000000",
        license_limits=[{"lcnsLmtNm": "소프트웨어사업자/1468"}],
    )
    assert req.notice_id == "R26BK00000001:000"
    assert req.mode is Mode.OPERATION
    n = req.notice
    assert n.org == "조달청" and n.demand_org == "○○부" and n.biz_no == "R26BK00000000"
    assert n.notice_kind is NoticeKind.PPS and n.notice_type is NoticeType.NEW
    assert n.posted_at == datetime(2026, 10, 2, 9, tzinfo=KST)
    sv = req.screen_values
    assert (sv.large_company_allowed, sv.is_info_project, sv.sme_competition_product) == (
        ScreenValue.YES, ScreenValue.YES, ScreenValue.NO)
    assert sv.industry_restriction is ScreenValue.SEE_NOTICE
    assert sv.industry_restriction_text == "소프트웨어사업자/1468"
    assert sv.tech_price_ratio == "90:10"
    assert [a.file_id for a in req.attachments] == ["f1", "f2"]
    assert req.filter_flags[0].code == "CHECK_INFORMATIZATION_CONTEXT"


def test_unknown_values_are_not_turned_into_no():
    req = build_analyze_request(
        prepared(informatization="값 없음", screen={"large_company_allowed": "칸 없음",
                                                  "middle_market_product": "확인 불가"}),
        request_id="r1",
    )
    sv = req.screen_values
    assert sv.large_company_allowed is ScreenValue.NO_FIELD
    assert sv.sme_competition_product is ScreenValue.EMPTY
    assert sv.is_info_project is ScreenValue.EMPTY
    assert sv.industry_restriction is ScreenValue.EMPTY  # 면허제한 조회 결과 없음
    assert req.notice.notice_kind is NoticeKind.SELF  # 칸 없음 = 기관 자체공고


def test_reissue_and_previous_rfp_fallback():
    p = prepared(is_rebid=True, file_2_name=None, file_2_url=None)
    req = build_analyze_request(p, request_id="r1", fallback_rfp={
        "url": "https://f/prev", "name": "제안요청서.hwp", "source_bid_no": "R26BK00000000"})
    assert req.notice.notice_type is NoticeType.REISSUE
    assert req.attachments[-1].file_id == "prev_rfp"
    assert req.attachments[-1].file_name == "[이전 공고 R26BK00000000] 제안요청서.hwp"


def test_missing_notice_date_is_rejected():
    with pytest.raises(ValueError):
        build_analyze_request(prepared(notice_date=None), request_id="r1")


def test_related_notice_from_stored_record():
    req = build_analyze_request(prepared(), request_id="r1")
    record = {"analyze_request": req.model_dump(mode="json"), "result": {"eligibility": {"overall": "INELIGIBLE"}}}
    rel = related_notice_from_record("R26BK00000001:000", record)
    assert rel.bid_no == "R26BK00000001" and rel.eligibility_overall.value == "INELIGIBLE"
    assert related_notice_from_record("k", {"analyze_request": None}) is None


def test_industry_check_is_decided_by_code():
    """업종제한은 면허제한정보 ↔ LG CNS 등록업종(공고일 기준) 대조로만 정한다."""
    from contracts.schemas import Verdict

    def check(limits):
        return build_analyze_request(prepared(), request_id="r1", license_limits=limits).industry_check.verdict

    assert check([{"lmtGrpNo": "1", "lcnsLmtNm": "소프트웨어사업자(컴퓨터관련서비스사업)/1468"},
                  {"lmtGrpNo": "1", "lcnsLmtNm": "정보통신공사업/0036"}]) is Verdict.ELIGIBLE
    assert check([{"lmtGrpNo": "1", "lcnsLmtNm": "미등록업종/4993"}]) is Verdict.INELIGIBLE
    assert check([]) is Verdict.ELIGIBLE  # API에 업종 조건 없음
    assert check(None) is Verdict.NEEDS_CHECK  # 조회 실패
    assert check([{"lmtGrpNo": "1", "lcnsLmtNm": "a/1468"}, {"lmtGrpNo": "2", "lcnsLmtNm": "b/0036"}]) is Verdict.NEEDS_CHECK  # 복수 그룹
