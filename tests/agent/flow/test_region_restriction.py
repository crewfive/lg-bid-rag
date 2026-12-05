"""G12 지역 제한 문장 → 최종 '가능'을 '확인 필요'로 (LG CNS 사업장 소재지 확인). LLM 없음.

문장은 공고 원문(공유 공고문서 111건 스캔, 2026-12-05)에서 그대로 옮겼다. 가점·공동수급·하도급은 원문에 없어 만든 예문이다.
"""

import pytest

from agent.agents.eligibility.output import DraftCondition, EligibilityDraft
from agent.agents.evidence import DraftEvidence
from agent.flow.guards import REGION_LABEL, REGION_REASON, apply_eligibility_guards, region_restriction
from agent.sources.documents import Page, ParsedDocument
from agent.tools.quote_check import check_quote
from contracts.schemas import AttachmentKind, ConditionItem, Overall, ParseStatus, ScreenValue, Verdict
from contracts.schemas import EvidenceSource as S
from tests.fixtures import FixtureDocumentSource, load_fixture_request

# 참여 제한 (해당 지역 업체만): 사람이 읽어 확정한 6건
RESTRICTED = {
    "R25BK00621847": "입찰공고일 전일 현재 전북특별자치도에 주된 영업소를 둔 업체 나. 「소프트웨어산업진흥법」에 의한 소프트웨어사업자",
    "R25BK00621847-RFP": "주된 사무소 소재지가 입찰공고일 전일부터 입찰일(낙찰자는 계약체결일)까지 전북특별자치도에 소재한 업체어어야 한다.",
    "R25BK00699458": ("견적공고일 전일부터 견적일(낙찰자는 계약체결일)까지 법인등기부등본상 본점 소재지(개인사업자인 경우에는 "
                      "사업자등록증 또는 관련법령에 따른 허가ㆍ인가ㆍ면허ㆍ등록ㆍ신고 등에 관련된 서류에 기재된 사업장의 소재지)가 "
                      "충청남도에 있는 업체 라. 「중소기업기본법」 제2조에 따른"),
    "R25BK00757328": ("입찰일(낙찰자는 계약체결일, 적격심사 대상자는 적격심사서류 제출일)까지 법인등기부상 본점소재지(개인사업자인 경우에는 "
                      "사업자등록증 또는 관련 법령에 따른 허가ㆍ인가ㆍ면허ㆍ등록ㆍ신고 등에 관련된 서류에 기재된 사업장의 소재지)를 "
                      "계속 경상남도에 소재한 자."),
    "R26BK01277333": "1) 입찰 공고일 전일부터 본점소재지가 전라남도에 있는 업체여야 하며 계약상대자 결정일(낙찰자는 계약 체결일)까지",
    "R26BK01277333-RFP": "입찰 공고일 전일부터 입찰일(낙찰자는 계약체결일)까지 주된 영업소가 순천시(관내)에 위치한 업체.",
    "R26BK01300553": ("입찰일(낙찰자는 계약체결일)까지 법인등기부상 본점소재지(개인사업자인 경우에는 사업자등록증 또는 관련 법령에 따른 "
                      "허가·인가·면허· 등록·신고 등에 관련된 서류에 기재된 사업장)가 수도권(인천광역시, 서울특별시, 경기도)에 있는 업체"),
    "R26BK01545165": "바. 사업자등록증상 본점(본사) 또는 사업장(지사)가 대구광역시 또는 경상북도에 소재하고 있는 업체",
}

# 제한 아님 (원문)
NOT_RESTRICTED = {
    "주소 칸": "사 업 실 적 증 명 서 신 청 인 업체명(상호) 대 표 자 영업소재지 전 화 번 호 사업자번호 증명서용도 제 출 처",
    "관내": "다. 위 치 : 순천시 관내 일원 라. 용역내용 : 불법 주정차 무인단속 시스템, 과태료 관리 시스템 유지관리",
    "관할 법원": "당사자 간 협의에 의한 해결이 불가능할 경우 이에 따른 소송 등 분쟁의 처리는 발주기관의 소재지를 관할하는 법원으로 하여야 함",
    "부도·파산": "다. 부도 또는 파산상태에 있는 업체는 본 입찰에 참가할 수 없습니다.",
    "지역제한입찰 일반 안내": ("② 제1항에도 불구하고 지역제한경쟁입찰을 부치는 경우 법인등기부상 본점소재지 기준일(본점소재지가 변경된 경우 "
                         "법인등기부상 본점소재지 변경일을 말한다)은 입찰공고일 전일로 하며"),
    "평가 항목": "2) 지역업체 참여도는 평가에서 제외하고, 배점한도를 적용합니다.",
    "법령 인용": ("ㅇ 입찰방식 : 지방자치단체를 당사자로 하는 계약에 관한 법률 시행령 제20조(제한입찰에 의할 계약과 제한사항 등) "
              "및 시행규칙 제24조(지역제한입찰의 대상), 제25조(제한입찰의 제한기준)의 규정에 의함"),
    "증빙 서류": "라. 사업자등록증 사본(원본대조필) 1부 (대구광역시 또는 경상북도 소재) ※ 이를 증명할 수 있는 서류 제출 시 인정",
}

# 제외어 (만든 예문): 지역 표현은 같지만 참여 제한이 아니다
EXCLUDED = {
    "가점": "본점 소재지가 경상북도에 소재한 업체는 신인도 평가에서 가점 1점을 부여한다.",
    "공동수급": "공동수급체 구성원 중 1개사 이상은 본점 소재지가 전라남도에 있는 업체로 구성하여야 한다.",
    "하도급": "하도급 시 본점 소재지가 충청남도에 있는 업체를 우선 고려한다.",
    "우대": "지역업체 우대: 본점 소재지가 광주광역시에 있는 업체",
}


def doc(text, kind=AttachmentKind.NOTICE_DOC, fid="f1", page=2):
    return ParsedDocument(file_id=fid, file_name=f"{fid}.hwp", kind=kind, parse_status=ParseStatus.SUCCESS,
                          pages=[Page(page=page, text=text)], fmt="hwp")


@pytest.mark.parametrize("name", sorted(RESTRICTED))
def test_restriction_sentences_are_found_with_a_quote_that_passes_quote_check(name):
    kind = AttachmentKind.RFP if name.endswith("-RFP") else AttachmentKind.NOTICE_DOC
    docs = [doc(RESTRICTED[name], kind=kind)]
    cand = region_restriction(docs)
    assert cand is not None and (cand.file_id, cand.page, cand.kind) == ("f1", 2, kind)
    assert check_quote(docs, cand.file_id, cand.page, cand.text)  # 인용 대조를 통과하는 원문 문장
    assert any(w in cand.text for w in ("업체", "자"))


@pytest.mark.parametrize("name", sorted(NOT_RESTRICTED))
def test_non_restriction_sentences_are_not_found(name):
    assert region_restriction([doc(NOT_RESTRICTED[name])]) is None


@pytest.mark.parametrize("name", sorted(EXCLUDED))
def test_preference_joint_and_subcontract_sentences_are_excluded(name):
    assert region_restriction([doc(EXCLUDED[name])]) is None


def test_only_notice_and_rfp_documents_are_scanned():
    sentence = RESTRICTED["R26BK01545165"]
    assert region_restriction([doc(sentence, kind=AttachmentKind.ETC)]) is None
    failed = doc(sentence).model_copy(update={"parse_status": ParseStatus.FAILED})
    assert region_restriction([failed]) is None


def test_whole_document_is_scanned_not_only_the_first_pages():
    pages = [Page(page=n, text="1. 과업 범위 시스템 유지관리") for n in range(1, 40)]
    pages.append(Page(page=40, text=RESTRICTED["R26BK01277333"]))
    d = ParsedDocument(file_id="f2", file_name="공고서.pdf", kind=AttachmentKind.NOTICE_DOC,
                       parse_status=ParseStatus.SUCCESS, pages=pages, fmt="pdf")
    assert region_restriction([d]).page == 40


# ---------------------------------------------------------------- 최종 판정

FORECAST = [  # tests/fakes.py의 fx_forecast_reissue 판정(가능)과 같은 근거
    ("LARGE_COMPANY", "ELIGIBLE", ["가능-3"], 2, "소프트웨어사업자를 선정하지 못하여 다시 발주하는 경우로서"),
    ("INDUSTRY", "ELIGIBLE", [], 3, "소프트웨어사업자(컴퓨터관련서비스사업, 업종코드 1468)로 신고한 자"),
    ("JOINT_CONTRACT", "ELIGIBLE", [], 3, "공동이행방식에 의한 공동수급을 허용하며"),
]


def guards(extra_conditions=(), region=True, overrides=None):
    req = load_fixture_request("fx_forecast_reissue")
    req = req.model_copy(update={"screen_values": req.screen_values.model_copy(update={"large_company_allowed": ScreenValue.YES})})
    docs = [FixtureDocumentSource().fetch(a) for a in req.attachments]
    if region:
        docs = [d.model_copy(update={"pages": d.pages + [Page(page=9, text=RESTRICTED["R26BK01545165"])]})
                if d.file_id == "f1" else d for d in docs]
    conds = [DraftCondition(item=ConditionItem(i), verdict=v, signal_codes=c,
                            evidence=DraftEvidence(source=S.NOTICE_DOC, file_id="f1", page=p, quote=q))
             for i, v, c, p, q in FORECAST]
    for k, v in (overrides or {}).items():
        conds = [c.model_copy(update=v) if c.item is ConditionItem(k) else c for c in conds]
    draft = EligibilityDraft(conditions=conds + list(extra_conditions), is_sw_project=True,
                             requirement_clause_fully_parsed=True, rfp_checked=True)
    return apply_eligibility_guards(draft, request=req, docs=docs, failed_keys=set()), docs


def test_without_region_sentence_the_fixture_is_eligible():
    e, _ = guards(region=False)
    assert e.overall is Overall.ELIGIBLE and not any(c.item_label == REGION_LABEL for c in e.conditions)


def test_eligible_with_region_sentence_becomes_needs_check_with_one_other_row():
    e, docs = guards()
    assert e.overall is Overall.NEEDS_CHECK
    rows = [c for c in e.conditions if c.item is ConditionItem.OTHER]
    assert len(rows) == 1
    r = rows[0]
    assert (r.item_label, r.verdict) == (REGION_LABEL, Verdict.NEEDS_CHECK)
    assert r.evidence.source is S.NOTICE_DOC and r.evidence.verified and (r.evidence.file_id, r.evidence.page) == ("f1", 9)
    assert check_quote(docs, r.evidence.file_id, r.evidence.page, r.evidence.quote)
    assert REGION_REASON in r.doc_text and e.waiting_reason == f"{REGION_LABEL}: {REGION_REASON}"
    # 다른 행은 '가능' 그대로 (보류로 바뀌지 않음)
    assert {c.item for c in e.conditions if c.verdict is Verdict.ELIGIBLE} >= {
        ConditionItem.LARGE_COMPANY, ConditionItem.INDUSTRY, ConditionItem.JOINT_CONTRACT}


def test_ineligible_stays_ineligible_without_region_row():
    e, _ = guards(overrides={"LARGE_COMPANY": {"verdict": "INELIGIBLE", "signal_codes": ["불가-2"]}})
    assert e.overall is Overall.INELIGIBLE and not any(c.item_label == REGION_LABEL for c in e.conditions)


def test_needs_check_stays_without_region_row():
    e, _ = guards(overrides={"LARGE_COMPANY": {"verdict": "NEEDS_CHECK", "signal_codes": []}})
    assert e.overall is Overall.NEEDS_CHECK and not any(c.item_label == REGION_LABEL for c in e.conditions)


def test_agent_region_row_judged_eligible_is_replaced_by_code_row():
    agent_row = DraftCondition(item=ConditionItem.OTHER, item_label="지역 제한 (본점 소재지)", verdict="ELIGIBLE",
                               signal_codes=[], evidence=DraftEvidence(source=S.NOTICE_DOC, file_id="f1", page=9,
                                                                       quote=RESTRICTED["R26BK01545165"]))
    e, _ = guards(extra_conditions=[agent_row])
    others = [c for c in e.conditions if c.item is ConditionItem.OTHER]
    assert e.overall is Overall.NEEDS_CHECK and [c.item_label for c in others] == [REGION_LABEL]
