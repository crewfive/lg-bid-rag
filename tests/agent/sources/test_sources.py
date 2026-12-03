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


def test_load_bid_results_joins_bidder_list(tmp_path):
    from openpyxl import Workbook

    from agent.flow.aggregate import _participated
    from agent.sources.bid_results import US, load_bid_results

    wb = Workbook()
    ws = wb.active
    ws.title = "개찰결과 106건"
    ws.append(["공고번호", "공고명", "게시일", "개찰일시", "진행상태", "낙찰자", "낙찰금액(원)"])
    ws.append(["R1", "가", "20260110", "2026-01-27 11:00:00", "개찰완료", "주식회사 케이티", 100])
    ws.append(["R2", "나", "20260111", "2026-01-28 11:00:00", "개찰완료", "주식회사 엘지씨엔에스", 200])
    xlsx = tmp_path / "개찰결과.xlsx"
    wb.save(xlsx)
    csv_ = tmp_path / "응찰기록.csv"
    csv_.write_text(
        "﻿공고번호,차수,공고명,수요기관,개찰일,참가수,LG응찰,LG순위,대기업응찰,1위,응찰업체\n"
        "R1,000,가,기관A,2026-01-27,4,Y,2,,주식회사 케이티,1위 주식회사 케이티 / 2 주식회사 엘지씨엔에스 / 위 다른회사 / 순위없음 끝회사\n"
        "R2,000,나,기관B,2026-01-28,1,Y,1,,,1위 주식회사 엘지씨엔에스\n",
        encoding="utf-8")
    r1, r2 = load_bid_results(xlsx, [csv_])
    assert (r1.org, r1.posted_at, r1.opened_at, r1.outcome) == ("기관A", date(2026, 1, 10), date(2026, 1, 27), "낙찰")
    assert [(b.rank, b.name) for b in r1.bidders] == [(1, "주식회사 케이티"), (2, US), (None, "다른회사"), (None, "끝회사")]
    assert r2.winner == US
    # 명단이 없어도 LG가 낙찰했으면 응찰로 센다
    assert _participated(r2.model_copy(update={"bidders": []})) and not _participated(r1.model_copy(update={"bidders": []}))
