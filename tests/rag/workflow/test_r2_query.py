"""RFP 요약 기반 R2 검색 질의 구성."""

from contracts.schemas import Budget, Domain, RfpSummary, TextItem
from rag.workflow.r2_query import build_r2_query
from tests.fixtures import load_fixture_request


def summary(scope: str, domains: list[Domain] | None = None) -> RfpSummary:
    absent = TextItem(text="기재 없음")
    return RfpSummary(
        scope=TextItem(text=scope), period=absent, budget=Budget(), staffing=absent,
        track_record=absent, evaluation=absent, cautions=absent, domains=domains or [],
    )


def test_uses_only_written_scope():
    notice = load_fixture_request("fx_forecast_reissue").notice.model_copy(update={
        "name": "도시 정보시스템 구축", "org": "발주기관 A"})
    rfp = summary("도시 데이터 플랫폼 구축. 주요 기능은 통합 검색이며 산출물은 설계서.",
                  [Domain.AI_INTELLIGENT, Domain.ISP_ISMP])

    query = build_r2_query(notice, rfp)

    assert query == "도시 데이터 플랫폼 구축. 주요 기능은 통합 검색이며 산출물은 설계서."
    assert notice.name not in query
    assert all(domain.value not in query for domain in rfp.domains)
    assert notice.org not in query


def test_missing_scope_does_not_fall_back_to_title_or_domain():
    notice = load_fixture_request("fx_forecast_reissue").notice.model_copy(update={
        "name": "  정보시스템   구축  "})
    assert build_r2_query(notice, summary("기재 없음", [Domain.NON_SW, Domain.NON_SW])) == ""
    assert build_r2_query(notice, summary("  \n  ", [Domain.NON_SW])) == ""
    assert build_r2_query(notice, summary("  정보시스템 구축  ")) == "정보시스템 구축"


def test_does_not_invent_task_from_other_summary_fields():
    notice = load_fixture_request("fx_forecast_reissue").notice.model_copy(update={"name": "  "})
    rfp = summary("기재 없음").model_copy(update={"staffing": TextItem(text="개발자 3명")})

    assert build_r2_query(notice, rfp) == ""
