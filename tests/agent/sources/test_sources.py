from datetime import date

from agent.sources.bid_results import FixtureBidResultSource
from tests.fixtures import BID_RESULTS


def test_search_never_returns_on_or_after_cutoff():
    rows = FixtureBidResultSource(BID_RESULTS).search(before=date(2026, 3, 1))
    assert rows and all(r.posted_at < date(2026, 3, 1) for r in rows)


def test_bid_results_built_from_history_column():
    rows = {r.bid_no: r for r in FixtureBidResultSource(BID_RESULTS).search(before=date(2027, 1, 1))}
    kac = rows["R26BK01439676"]
    assert kac.winner == "엘지씨엔에스" and len(kac.bidders) == 3
    assert rows["R26BK01284664"].outcome == "유찰" and rows["R26BK01284664"].winner is None


def test_search_by_org_and_keywords():
    src = FixtureBidResultSource(BID_RESULTS)
    rows = src.search(before=date(2027, 1, 1), org="기상청")
    assert rows and all(r.org == "기상청" for r in rows)
    rows = src.search(before=date(2027, 1, 1), keywords=["ISMP"])
    assert rows and all("ISMP" in r.name for r in rows)


# classify_kind 공고서 패턴 (2026-11-23 확정): '재공고'·'공고(' 추가, '정정공고' 키워드는 넣지 않음
from agent.sources.documents import classify_kind  # noqa: E402
from contracts.schemas import AttachmentKind  # noqa: E402


def test_classify_reissue_notice_as_notice_doc():
    assert classify_kind("재공고-1468(국가_협상_오프_정량+정성+오프+비방+대기업예외)V.2.hwp") is AttachmentKind.NOTICE_DOC


def test_classify_notice_paren_as_notice_doc():
    assert classify_kind("공고(STEP AI+x 정보화전략계획(ISP) 사업).hwp") is AttachmentKind.NOTICE_DOC


def test_classify_correction_notice_guide_stays_etc():
    assert classify_kind("정정공고 안내문.hwp") is AttachmentKind.ETC


def test_classify_correction_notice_paren_is_notice_doc():
    # '공고(' 키워드로 NOTICE_DOC (특별 처리 안 함, 기존 '정정공고서' 동작과 같음)
    assert classify_kind("정정공고(입찰참가자격 변경).hwp") is AttachmentKind.NOTICE_DOC
    assert classify_kind("정정공고서_R26BK01481295001.hwp") is AttachmentKind.NOTICE_DOC


def test_classify_rfp_keyword_still_wins():
    assert classify_kind("★제안요청서(한국석유관리원 정보통신망 운영 사업)_재공고 1부.pdf") is AttachmentKind.RFP


def test_default_source_has_no_results():
    # 낙찰정보 API 연동 전 운영 기본값: 더미 없이 '결과 없음'
    assert FixtureBidResultSource().search(before=date(2027, 1, 1)) == []
