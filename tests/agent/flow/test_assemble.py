from agent.flow.assemble import map_ai_opinion
from contracts.schemas import AiOpinion as A
from contracts.schemas import FitnessOpinion as F
from contracts.schemas import Overall


def test_opinion_mapping():
    assert map_ai_opinion(Overall.INELIGIBLE, None, False) is A.RECOMMEND_EXCLUDE
    assert map_ai_opinion(Overall.ELIGIBLE, F.HIGH, False) is A.RECOMMEND_REVIEW
    assert map_ai_opinion(Overall.ELIGIBLE, F.MEDIUM, False) is A.RECOMMEND_REVIEW  # 보통도 검토 (이분법)
    assert map_ai_opinion(Overall.ELIGIBLE, F.LOW, False) is A.RECOMMEND_EXCLUDE
    assert map_ai_opinion(Overall.ELIGIBLE, F.LOW, True) is A.RECOMMEND_EXCLUDE
    assert map_ai_opinion(Overall.ELIGIBLE, F.HIGH, True) is A.HOLD  # G9
    assert map_ai_opinion(Overall.NEEDS_CHECK, None, False) is A.HOLD


def test_notice_period_falls_back_to_period_extracted_from_documents():
    """나라장터 API에는 사업기간 칸이 없어 서버 입력은 비어 있다 → 에이전트가 문서에서 뽑은 값으로 채움."""
    from agent.flow.assemble import build_notice_info
    from contracts.schemas import Budget, Evidence, EvidenceSource, RfpSummary, TextItem
    from tests.fixtures import load_fixture_request

    notice = load_fixture_request("fx_forecast_reissue").notice
    nd = TextItem(text="기재 없음")
    summary = RfpSummary(
        scope=nd, staffing=nd, track_record=nd, evaluation=nd, cautions=nd, budget=Budget(),
        period=TextItem(text="계약일로부터 9개월", evidence=Evidence(source=EvidenceSource.RFP, label="제안요청서 p.3")),
    )
    no_period = notice.model_copy(update={"period": None})
    assert build_notice_info(no_period, summary).period == "계약일로부터 9개월"
    assert build_notice_info(notice, summary).period == "계약일로부터 10개월"  # 서버 값이 있으면 그대로
    assert build_notice_info(no_period, summary.model_copy(update={"period": nd})).period is None  # 문서에도 없으면 null
    assert build_notice_info(no_period, None).period is None  # 제안요청서 분석 전 (WAITING_HUMAN 등)


def test_api_budget_uses_notice_amount_plus_vat():
    """나라장터 API 금액이 있으면 LLM이 옮겨 적은 금액 대신 그 값을 쓴다 (추정가격 + 부가세 = 공고서 사업금액)."""
    from agent.flow.assemble import api_budget
    from contracts.schemas import EvidenceSource
    from tests.fixtures import load_fixture_request

    notice = load_fixture_request("fx_forecast_reissue").notice
    with_vat = notice.model_copy(update={"amount": 17_335_454_545, "vat": 1_733_545_455})
    b = api_budget(with_vat)
    assert b.amount == 19_069_000_000 and b.vat_included
    assert b.evidence.source is EvidenceSource.HEADER and b.evidence.verified

    b = api_budget(with_vat.model_copy(update={"vat": None}))
    assert b.amount == 17_335_454_545 and not b.vat_included  # 부가세 모르면 추정가격 그대로, 부가세 제외 표시

    assert api_budget(with_vat.model_copy(update={"amount": None})) is None  # API 금액 없으면 LLM 값 사용


def test_doc_period_takes_period_line_from_documents():
    """문서의 기간 줄은 코드가 그대로 뽑는다. 제안요청서가 공고서보다 우선, '접수기한' 같은 줄은 무시."""
    from agent.flow.assemble import doc_period
    from agent.sources.documents import Page, ParsedDocument
    from contracts.schemas import AttachmentKind, EvidenceSource, ParseStatus

    def doc(fid, kind, *texts):
        return ParsedDocument(file_id=fid, file_name=f"{fid}.hwp", kind=kind, parse_status=ParseStatus.SUCCESS,
                              pages=[Page(page=i + 1, text=t) for i, t in enumerate(texts)], unit="chunk")

    notice = doc("f1", AttachmentKind.NOTICE_DOC, "제안서 접수기한 : 2026-02-03", "납 품 기 한 : 계약 후 330일 이내\n사업금액")
    p = doc_period([notice])
    assert p.text == "계약 후 330일 이내"
    assert p.evidence.source is EvidenceSource.NOTICE_DOC and p.evidence.page == 2 and p.evidence.label == "공고서 구간 2"

    rfp = doc("f2", AttachmentKind.RFP, "3. 사업 기간: 계약일로부터 10개월")
    assert doc_period([notice, rfp]).text == "계약일로부터 10개월"
    assert doc_period([doc("f3", AttachmentKind.NOTICE_DOC, "사업기간 및 예산")]) is None  # 없으면 LLM 값 사용
