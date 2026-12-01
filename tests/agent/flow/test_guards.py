from agent.agents.eligibility.output import DraftCondition, EligibilityDraft
from agent.agents.evidence import DraftEvidence
from agent.flow.guards import apply_eligibility_guards, file_name_conflicts, no_documents_eligibility
from contracts.schemas import ConditionItem, Match, NoticeKind, Overall, ScreenValue, Verdict
from contracts.schemas import EvidenceSource as S
from tests.fixtures import FixtureDocumentSource
from tests.fixtures import load_fixture_request

FORECAST_Q = "소프트웨어사업자를 선정하지 못하여 다시 발주하는 경우로서"
EDUFINE_Q = "매출액 8천억원 이상인 대기업 소프트웨어 사업자는 본 입찰에 참여할 수 없으며"


def ctx(fid, **screen):
    req = load_fixture_request(fid)
    if screen:
        req = req.model_copy(update={"screen_values": req.screen_values.model_copy(update=screen)})
    src = FixtureDocumentSource()
    return req, [src.fetch(a) for a in req.attachments]


def cond(item, verdict, codes, src=S.NOTICE_DOC, fid="f1", page=3, quote="x"):
    return DraftCondition(
        item=item, verdict=verdict, signal_codes=codes,
        evidence=DraftEvidence(source=src, file_id=fid, page=page, quote=quote),
    )


def draft(*conds, parsed=True, rfp=True, sw=True):
    return EligibilityDraft(
        conditions=list(conds), is_sw_project=sw, requirement_clause_fully_parsed=parsed, rfp_checked=rfp
    )


def run(fid, d, failed=frozenset(), **screen):
    req, docs = ctx(fid, **screen)
    return apply_eligibility_guards(d, request=req, docs=docs, failed_keys=set(failed))


def row(e, item):
    return next(c for c in e.conditions if c.item is item)


def test_g1_ineligible_with_screen_only_becomes_needs_check():
    e = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-4"], src=S.SCREEN, fid=None, page=None)))
    assert e.overall is Overall.NEEDS_CHECK and e.waiting_reason


def test_g1_ineligible_with_unverified_quote_becomes_needs_check():
    e = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-2"], quote="문서에 없는 문장")))
    assert e.overall is Overall.NEEDS_CHECK


def test_verified_ineligible_stays_and_others_skipped():
    e = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-2"], quote=EDUFINE_Q)))
    assert e.overall is Overall.INELIGIBLE and e.early_exit_reason
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.match is Match.MATCH and lc.signal_code == "불가-2" and lc.evidence.verified
    assert row(e, ConditionItem.SME_COMPETITION).verdict is Verdict.SKIPPED  # G8 고정 4행
    assert len(e.conditions) == 4


def test_g2_ineligible_4_requires_full_parse_and_rfp():
    e = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-4"], quote=EDUFINE_Q), rfp=False))
    assert e.overall is Overall.NEEDS_CHECK


def test_g4_conflicting_signals_needs_check():
    e = run("fx_forecast_reissue", draft(cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-3", "불가-1"], page=2, quote=FORECAST_Q)))
    assert e.overall is Overall.NEEDS_CHECK


def test_verifier_failed_key_becomes_needs_check():
    c = cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-3"], page=2, quote=FORECAST_Q)
    e = run("fx_forecast_reissue", draft(c), failed={"LARGE_COMPANY:"})
    assert e.overall is Overall.NEEDS_CHECK


def test_doc_with_screen_see_notice_is_doc_priority():
    """화면이 판정을 정하지 않는 값(공고서참조)이면 본문 근거로 판정하고 '본문 기준'으로 표시."""
    q = "소프트웨어사업자(컴퓨터관련서비스사업, 업종코드 1468)로 신고한 자"
    e = run("fx_forecast_reissue", draft(cond(ConditionItem.INDUSTRY, "ELIGIBLE", [], page=3, quote=q)))
    ind = row(e, ConditionItem.INDUSTRY)
    assert ind.verdict is Verdict.ELIGIBLE and ind.match is Match.DOC_PRIORITY and ind.evidence.label == "공고서 p.3"
    assert row(e, ConditionItem.JOINT_CONTRACT).verdict is Verdict.ELIGIBLE  # 공동수급은 참여 자격을 막지 않음
    assert row(e, ConditionItem.LARGE_COMPANY).verdict is Verdict.NEEDS_CHECK  # 빠진 행 + 화면 '아니오'는 사람 확인


def test_g10_page_out_of_range_unverified():
    e = run("fx_forecast_reissue", draft(cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-3"], page=999, quote="다시 발주")))
    assert e.overall is Overall.NEEDS_CHECK
    assert row(e, ConditionItem.LARGE_COMPANY).evidence.verified is False


def test_g5_no_documents():
    req, _ = ctx("fx_forecast_reissue")
    e = no_documents_eligibility(req, [])
    assert e.overall is Overall.NEEDS_CHECK and e.waiting_reason
    assert row(e, ConditionItem.LARGE_COMPANY).match is Match.UNVERIFIABLE


def test_g6_self_notice_without_rfp_check_needs_check():
    q = "모든 소프트웨어사업자의 참여가 가능합니다"
    e = run("fx_kosaf_ismp", draft(cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-2"], src=S.RFP, fid="f2", page=6, quote=q), rfp=False))
    assert e.overall is Overall.NEEDS_CHECK


def test_file_name_conflict_detected_for_kimst():
    req, _ = ctx("fx_kimst_maint")
    rows = file_name_conflicts(req)
    assert rows and rows[0].item is ConditionItem.SME_COMPETITION and rows[0].match is Match.MISMATCH


def test_file_name_conflict_overrides_screen_based_sme_row():
    q = "모든 소프트웨어사업자가 입찰에 참여할 수 있습니다"
    d = draft(
        cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-1", "가능-2"], page=2, quote=q),
        cond(ConditionItem.SME_COMPETITION, "ELIGIBLE", [], src=S.SCREEN, fid=None, page=None, quote=None),
    )
    e = run("fx_kimst_maint", d)
    assert e.overall is Overall.NEEDS_CHECK
    assert row(e, ConditionItem.SME_COMPETITION).verdict is Verdict.NEEDS_CHECK


def test_missing_large_company_row_with_screen_no_is_not_eligible():
    # LLM이 대기업 행을 빠뜨림 + 화면 대기업 '아니오' → 화면값으로 '가능'을 채우면 안 됨 (G8)
    d = draft(cond(ConditionItem.INDUSTRY, "ELIGIBLE", [], page=3,
                   quote="소프트웨어사업자(컴퓨터관련서비스사업, 업종코드 1468)로 신고한 자"))
    e = run("fx_forecast_reissue", d)
    assert row(e, ConditionItem.LARGE_COMPANY).verdict is not Verdict.ELIGIBLE
    assert e.overall is Overall.NEEDS_CHECK


def test_llm_human_source_is_not_verified():
    d = draft(DraftCondition(item=ConditionItem.LARGE_COMPANY, verdict="ELIGIBLE", signal_codes=["가능-2"],
                             evidence=DraftEvidence(source="HUMAN", quote="담당자 확인함")))
    assert run("fx_forecast_reissue", d).overall is Overall.NEEDS_CHECK


def test_screen_evidence_contradicting_screen_is_needs_check():
    # 화면 대기업 '아니오'인데 SCREEN 근거로 '가능' (G3)
    d = draft(DraftCondition(item=ConditionItem.LARGE_COMPANY, verdict="ELIGIBLE", evidence=DraftEvidence(source="SCREEN")))
    assert run("fx_forecast_reissue", d).overall is Overall.NEEDS_CHECK


def test_screen_evidence_consistent_with_screen_is_ok():
    d = draft(DraftCondition(item=ConditionItem.SME_COMPETITION, verdict="ELIGIBLE", evidence=DraftEvidence(source="SCREEN")))
    e = run("fx_patent_research", d, sme_competition_product=ScreenValue.NO)
    assert row(e, ConditionItem.SME_COMPETITION).verdict is Verdict.ELIGIBLE


def test_self_notice_without_rfp_check_cannot_early_exit():
    # 자체공고는 RFP 확인 없이 '불가'로 조기 종료하지 않음 (G6, 판정 방향 무관)
    d = draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-2"], page=3, quote=EDUFINE_Q), rfp=False)
    req, docs = ctx("fx_edufine_pmo")
    req = req.model_copy(update={"notice": req.notice.model_copy(update={"notice_kind": NoticeKind.SELF})})
    e = apply_eligibility_guards(d, request=req, docs=docs, failed_keys=set())
    assert e.overall is Overall.NEEDS_CHECK


def test_chunk_document_label_uses_section_not_page():
    from agent.flow.guards import evidence_label
    from agent.sources.documents import ParsedDocument
    from contracts.schemas import AttachmentKind, EvidenceSource, ParseStatus

    hwp = ParsedDocument(file_id="f1", file_name="공고서.hwp", kind=AttachmentKind.NOTICE_DOC,
                         parse_status=ParseStatus.SUCCESS, unit="chunk")
    pdf = hwp.model_copy(update={"unit": "page"})
    assert evidence_label(EvidenceSource.NOTICE_DOC, 3, hwp) == "공고서 구간 3"
    assert evidence_label(EvidenceSource.NOTICE_DOC, 3, pdf) == "공고서 p.3"
    assert evidence_label(EvidenceSource.RFP, None, hwp) == "제안요청서"


# ---- 화면 '공고서 본문' 칸(doc_text)은 항상 채워진다
def test_downgraded_row_doc_text_explains_why():
    # 중기간경쟁제품은 이제 결정 규칙(화면 '아니오' → 가능)으로 처리하므로 G1이 걸리는 대기업 행으로 확인
    d = draft(DraftCondition(item=ConditionItem.LARGE_COMPANY, verdict="INELIGIBLE", signal_codes=["불가-4"],
                             reasoning="대기업 참여 제한 사업으로 보임",
                             evidence=DraftEvidence(source=S.SCREEN)))
    e = run("fx_edufine_pmo", d)
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.verdict is Verdict.NEEDS_CHECK
    assert "본문 근거가 확인되지 않음" in lc.doc_text and "대기업 참여 제한" in lc.doc_text


def test_verified_quote_fills_doc_text_when_llm_left_it_empty():
    e = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-2"], quote=EDUFINE_Q)))
    assert row(e, ConditionItem.LARGE_COMPANY).doc_text == EDUFINE_Q
    assert e.early_exit_reason.count(EDUFINE_Q) == 1  # 인용이 사유에 두 번 나오지 않음


def test_response_omits_internal_fields():
    e = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-2"], quote=EDUFINE_Q)))
    dumped = e.model_dump(mode="json")["conditions"][0]
    assert "signal_code" not in dumped and "screen_value" not in dumped
    assert "verified" not in dumped["evidence"]  # 검증된 근거는 verified를 생략
    bad = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-2"], quote="없는 문장")))
    ev = row(bad, ConditionItem.LARGE_COMPANY).evidence
    assert ev.model_dump(mode="json")["verified"] is False  # 미검증은 명시


def _without_rfp(fid):
    from contracts.schemas import AttachmentKind

    req, docs = ctx(fid)
    keep = [d for d in docs if d.kind is not AttachmentKind.RFP]
    req = req.model_copy(update={"attachments": [a for a in req.attachments if a.file_id in {d.file_id for d in keep}]})
    return req, keep


def test_rfp_checked_claim_is_ignored_when_no_rfp_document_parsed():
    """LLM이 rfp_checked=true라고 해도 제안요청서를 실제로 파싱하지 못했으면 믿지 않는다 (G2)."""
    req, docs = _without_rfp("fx_edufine_pmo")
    d = draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-4"], quote=EDUFINE_Q), rfp=True)
    e = apply_eligibility_guards(d, request=req, docs=docs, failed_keys=set())
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.verdict is Verdict.NEEDS_CHECK
    assert "제안요청서" in lc.doc_text  # 상세 사유는 본문 칸, 근거 요약은 짧은 문장


def test_self_notice_without_rfp_is_judged_by_notice_alone():
    """자체공고에 제안요청서가 없으면 공고서가 판단할 수 있는 유일한 문서 → 공고서 전체에 대기업 제한 문장이 없으면 가능
    (2026-10-17 결정. 이전에는 G6로 확인 필요). LLM의 rfp_checked=true는 여전히 무시한다."""
    req, docs = _without_rfp("fx_kosaf_ismp")
    q = "경쟁입찰 참가자격을 갖춘 자"  # 공고서 p.2 실제 문장 (인용 검증은 통과)
    d = draft(cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-5"], page=2, quote=q), rfp=True)
    e = apply_eligibility_guards(d, request=req, docs=docs, failed_keys=set())
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.verdict is Verdict.ELIGIBLE and lc.signal_code == "가능-6" and "공고서 전체" in lc.doc_text


# ---------------------------------------------------------------- 결정 규칙 가드 (LLM 오판 방지)

SME_RULE_Q = "본 사업은 중소기업자간 경쟁제품으로 중소기업만 참여할 수 있습니다"


def _with_page(docs, text, fid="f1", page=9):
    """f1 문서에 쪽을 하나 덧붙인다 (원문에 있는 인용으로 만들기 위함)."""
    from agent.sources.documents import Page

    return [d.model_copy(update={"pages": d.pages + [Page(page=page, text=text)]}) if d.file_id == fid else d for d in docs]


def test_joint_contract_never_blocks_participation():
    """공동수급 불허여도 LG CNS는 단독 입찰 가능 (자격확인_2026 주의 9)."""
    e = run("fx_patent_research", draft(cond(ConditionItem.JOINT_CONTRACT, "INELIGIBLE", [], page=3, quote="2. 공동수급: 불허")))
    jc = row(e, ConditionItem.JOINT_CONTRACT)
    assert jc.verdict is Verdict.ELIGIBLE and jc.evidence.verified
    assert e.overall is not Overall.INELIGIBLE


def test_joint_contract_row_filled_as_eligible_even_without_screen_value():
    lc = cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-5"], page=2, quote="경쟁입찰 참가자격을 갖춘 자")
    e = run("fx_patent_research", draft(lc, sw=False), joint_contract=ScreenValue.EMPTY)
    assert row(e, ConditionItem.JOINT_CONTRACT).verdict is Verdict.ELIGIBLE


def test_sme_ineligible_with_quote_not_in_document_falls_back_to_screen_no():
    """실제 사례(R26BK01259560): 회사 정보·신호 예시 문장을 공고 인용처럼 내고 불가 → 화면 '아니오'로 가능."""
    d = draft(cond(ConditionItem.SME_COMPETITION, "INELIGIBLE", [], page=2, quote="중소기업ㆍ소상공인확인서를 소지한 자"))
    e = run("fx_forecast_reissue", d)
    sme = row(e, ConditionItem.SME_COMPETITION)
    assert sme.verdict is Verdict.ELIGIBLE and sme.evidence.source is S.SCREEN


def test_sme_ineligible_based_on_large_company_sentence_falls_back_to_screen_no():
    """edufine: 48조 대기업 제한 문장(불가-2)을 중기간경쟁제품 근거로 쓴 경우."""
    d = draft(
        cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-3"], page=2, quote=FORECAST_Q),
        cond(ConditionItem.SME_COMPETITION, "INELIGIBLE", ["불가-2"], page=2, quote=FORECAST_Q),
    )
    e = run("fx_forecast_reissue", d)
    sme = row(e, ConditionItem.SME_COMPETITION)
    assert sme.verdict is Verdict.ELIGIBLE and sme.evidence.source is S.SCREEN
    assert sme.match is Match.MATCH


def test_sme_eligible_without_evidence_uses_screen_no():
    d = draft(DraftCondition(item=ConditionItem.SME_COMPETITION, verdict="ELIGIBLE"))
    e = run("fx_forecast_reissue", d)
    sme = row(e, ConditionItem.SME_COMPETITION)
    assert sme.verdict is Verdict.ELIGIBLE and sme.evidence.source is S.SCREEN


def test_sme_ineligible_with_real_sme_restriction_sentence():
    d = draft(cond(ConditionItem.SME_COMPETITION, "INELIGIBLE", ["불가-3"], page=9, quote=SME_RULE_Q))
    # 화면 '예' + 본문 제한 문장 → 일치, 불가 확정
    req, docs = ctx("fx_forecast_reissue", sme_competition_product=ScreenValue.YES)
    e = apply_eligibility_guards(d, request=req, docs=_with_page(docs, SME_RULE_Q), failed_keys=set())
    assert row(e, ConditionItem.SME_COMPETITION).verdict is Verdict.INELIGIBLE and e.overall is Overall.INELIGIBLE
    # 화면 '아니오' + 본문 제한 문장 → 공고서 우선 (주의 1), 불가
    req, docs = ctx("fx_forecast_reissue")
    e = apply_eligibility_guards(d, request=req, docs=_with_page(docs, SME_RULE_Q), failed_keys=set())
    sme = row(e, ConditionItem.SME_COMPETITION)
    assert sme.verdict is Verdict.INELIGIBLE and sme.match is Match.DOC_PRIORITY


def test_sme_ineligible_without_sme_sentence_and_no_screen_value_needs_check():
    d = draft(cond(ConditionItem.SME_COMPETITION, "INELIGIBLE", ["불가-2"], page=2, quote="경쟁입찰 참가자격을 갖춘 자"))
    e = run("fx_kosaf_ismp", d)  # 자체공고: 중기간 화면 칸 없음
    assert row(e, ConditionItem.SME_COMPETITION).verdict is Verdict.NEEDS_CHECK


def test_ineligible_with_signal_code_of_another_condition_needs_check():
    """대기업 신호(불가-1)를 업종 행에 붙인 불가 판정은 믿지 않는다."""
    d = draft(cond(ConditionItem.INDUSTRY, "INELIGIBLE", ["불가-1"], page=3, quote=EDUFINE_Q))
    e = run("fx_edufine_pmo", d)
    ind = row(e, ConditionItem.INDUSTRY)
    assert ind.verdict is Verdict.NEEDS_CHECK
    assert "업종제한" in e.waiting_reason


# ---------------------------------------------------------------- 화면과 본문이 다르면 공고서 우선 (2026-10-17, 사람 확인 규칙 삭제)

MISMATCH_REASON = "화면값과 공고서 본문이 달라 확인이 필요합니다"
INSUFFICIENT_REASON = "근거가 부족하므로 확인이 필요합니다"


def test_screen_and_document_differ_document_wins():
    """화면 대기업 '아니오'인데 공고서에 재발주 예외(가능) → 원문 대조를 통과한 공고서를 따른다 (예보시스템 재공고 정답)."""
    e = run("fx_forecast_reissue", draft(cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-3"], page=2, quote=FORECAST_Q)))
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.verdict is Verdict.ELIGIBLE and lc.match is Match.DOC_PRIORITY and lc.evidence.verified
    assert "대기업" not in (e.waiting_reason or "")


def test_document_ineligible_against_screen_eligible_document_wins():
    req, docs = ctx("fx_kimst_maint")  # 화면 대기업 '예'
    q = "상호출자제한기업집단에 속하는 기업은 입찰에 참여할 수 없습니다"
    docs = _with_page(docs, q)
    d = draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-1"], page=9, quote=q))
    e = apply_eligibility_guards(d, request=req, docs=docs, failed_keys=set())
    assert row(e, ConditionItem.LARGE_COMPANY).verdict is Verdict.INELIGIBLE
    assert e.overall is Overall.INELIGIBLE


def test_non_sw_project_with_screen_no_is_not_a_mismatch():
    """대기업 제한은 SW 사업에만 걸린다: SW가 아닌 사업이면 화면 '아니오'여도 본문(가능-5)과 다르지 않음."""
    q = "경쟁입찰 참가자격을 갖춘 자"
    e = run("fx_patent_research", draft(cond(ConditionItem.LARGE_COMPANY, "ELIGIBLE", ["가능-5"], page=2, quote=q), sw=False))
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.verdict is Verdict.ELIGIBLE and lc.match is Match.DOC_PRIORITY


def test_insufficient_evidence_is_mismatch_with_friendly_reason():
    """근거 부족도 MISMATCH로 표시하고, 근거 요약에는 '근거가 부족하므로 확인이 필요합니다'."""
    e = run("fx_edufine_pmo", draft(cond(ConditionItem.LARGE_COMPANY, "INELIGIBLE", ["불가-4"], src=S.SCREEN, fid=None, page=None)))
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.match is Match.MISMATCH
    assert e.waiting_reason.startswith(f"대기업 참여제한: {INSUFFICIENT_REASON}")
    assert "본문 근거가 확인되지 않음" in lc.doc_text  # 상세 사유는 본문 칸에 그대로


# ---- 근거 칸이 비어도 화면값이 설명하는 '가능'은 화면 근거로 채운다
def no_ev(item, verdict="ELIGIBLE", **kw):
    return DraftCondition(item=item, verdict=verdict, **kw)


def test_eligible_without_evidence_uses_screen_value_when_it_implies_eligible():
    d = draft(no_ev(ConditionItem.LARGE_COMPANY, signal_codes=["가능-2"]))
    e = run("fx_forecast_reissue", d, large_company_allowed=ScreenValue.YES)
    lc = row(e, ConditionItem.LARGE_COMPANY)
    assert lc.verdict is Verdict.ELIGIBLE and lc.match is Match.MATCH
    assert lc.evidence.source is S.SCREEN and lc.evidence.verified


def test_eligible_without_evidence_still_needs_check_when_screen_says_no():
    d = draft(no_ev(ConditionItem.LARGE_COMPANY))
    e = run("fx_forecast_reissue", d, large_company_allowed=ScreenValue.NO)
    assert row(e, ConditionItem.LARGE_COMPANY).verdict is Verdict.NEEDS_CHECK


def test_industry_eligible_without_doc_quote_needs_check():
    # 업종은 화면값(공고서참조)만으로 판단할 수 없으므로 원문 인용이 있어야 한다
    d = draft(no_ev(ConditionItem.INDUSTRY))
    e = run("fx_forecast_reissue", d, industry_restriction=ScreenValue.SEE_NOTICE)
    assert row(e, ConditionItem.INDUSTRY).verdict is Verdict.NEEDS_CHECK


def test_evidence_gaps_lists_only_rows_the_screen_cannot_explain():
    from agent.flow.guards import evidence_gaps

    req, _ = ctx("fx_forecast_reissue", large_company_allowed=ScreenValue.YES,
                 industry_restriction=ScreenValue.SEE_NOTICE)
    d = draft(
        no_ev(ConditionItem.LARGE_COMPANY),  # 화면 YES → 화면이 설명함
        no_ev(ConditionItem.INDUSTRY),  # 인용 필요
        no_ev(ConditionItem.JOINT_CONTRACT),  # 항상 가능
        no_ev(ConditionItem.SME_COMPETITION, "NEEDS_CHECK"),  # 확인 필요는 근거 불필요
        DraftCondition(item=ConditionItem.OTHER, item_label="수행 실적", verdict="ELIGIBLE",
                       evidence=DraftEvidence(source="모르는출처")),  # 출처 인식 실패
    )
    assert [g.key for g in evidence_gaps(d, req)] == ["INDUSTRY:", "OTHER:수행 실적"]


def test_evidence_gaps_sends_back_screen_evidence_that_contradicts_the_screen():
    # R3 예비 측정 R26BK01404313: 화면 대기업 NO인데 '가능'의 근거를 SCREEN으로 냄 → 재작업 없이 확인 필요로 끝났다
    from agent.flow.guards import evidence_gaps

    req, _ = ctx("fx_forecast_reissue", large_company_allowed=ScreenValue.NO,
                 sme_competition_product=ScreenValue.NO)
    screen = DraftEvidence(source="SCREEN")
    d = draft(
        DraftCondition(item=ConditionItem.LARGE_COMPANY, verdict="ELIGIBLE", evidence=screen),  # 화면과 반대 → 재작업
        DraftCondition(item=ConditionItem.SME_COMPETITION, verdict="ELIGIBLE", evidence=screen),  # 화면과 같음 → 통과
    )
    assert [g.key for g in evidence_gaps(d, req)] == ["LARGE_COMPANY:"]


# ---------------------------------------------------------------- G11 '제한 문구 없음' (5주차 개선)
# 코드가 문서 전체에서 '대기업'·'중소기업' 문장을 뽑고, 없으면 바로 가능 / 있으면 그 문장만 근거 검증 Agent가 판단
from agent.agents.verifier.output import RestrictionResult  # noqa: E402
from agent.flow.guards import evidence_gaps, is_absence_claim, restriction_candidates  # noqa: E402
from agent.sources.documents import Page, ParsedDocument  # noqa: E402
from contracts.schemas import AttachmentKind, ParseStatus  # noqa: E402

CLAUSE = "입찰참가자격 1. 국가종합전자조달시스템 입찰참가자격 등록 2. 소프트웨어사업자(1468) 신고"
LC, SME = ConditionItem.LARGE_COMPANY, ConditionItem.SME_COMPETITION


def plain_docs(*extra):
    """자체공고 문서 (춘해보건대 같은 경우). extra 문장을 제안요청서에 덧붙인다."""
    mk = lambda fid, name, kind, text: ParsedDocument(  # noqa: E731
        file_id=fid, file_name=name, kind=kind, parse_status=ParseStatus.SUCCESS, pages=[Page(page=1, text=text)]
    )
    return [
        mk("f1", "1. 입찰공고(제2026-24호).pdf", AttachmentKind.NOTICE_DOC, CLAUSE),
        mk("f2", "2. 제안요청서.hwp", AttachmentKind.RFP, "사업 개요. " + " ".join(extra)),
    ]


def sme_clause_docs(*extra):
    """참가자격 조항 자체에 중소기업 관련 문장이 있는 문서 (Agent가 판단해야 하는 경우)."""
    mk = lambda fid, kind, text: ParsedDocument(  # noqa: E731
        file_id=fid, file_name=fid, kind=kind, parse_status=ParseStatus.SUCCESS, pages=[Page(page=1, text=text)])
    return [mk("f1", AttachmentKind.NOTICE_DOC, "입찰참가자격 1. 소프트웨어사업자 신고 2. 중소기업 참여 확대 정책에 따름. " + " ".join(extra)),
            mk("f2", AttachmentKind.RFP, "사업 개요.")]


def run_self(d, docs, review=None, failed=frozenset()):
    req = load_fixture_request("fx_kosaf_ismp")  # 자체공고, 화면 대기업·중기간 칸 없음
    return apply_eligibility_guards(d, request=req, docs=docs, failed_keys=set(failed), restriction_review=review)


def nc(item, codes=()):
    """춘해 실제 출력처럼 Agent가 확인 필요, 근거=화면, 신호 없음."""
    return cond(item, "NEEDS_CHECK", list(codes), src=S.SCREEN, fid=None, page=None, quote=None)


def test_g11_no_related_sentence_becomes_eligible_without_agent():
    e = run_self(draft(nc(LC), nc(SME), parsed=False, rfp=False), plain_docs())
    lc, sme = row(e, LC), row(e, SME)
    assert lc.verdict is Verdict.ELIGIBLE and lc.signal_code == "가능-6" and "코드 확인" in lc.doc_text
    assert sme.verdict is Verdict.ELIGIBLE and sme.signal_code == "가능-7"


def test_g11_related_sentence_without_review_needs_check():
    e = run_self(draft(nc(LC)), plain_docs("중소기업과의 상생협력 계획을 평가에 반영합니다. 대기업은 하도급 계획서를 제출합니다."))
    assert row(e, LC).verdict is Verdict.NEEDS_CHECK


def test_g11_related_sentence_reviewed_as_not_restriction_becomes_eligible():
    """'대기업'이 하도급 안내처럼 다른 뜻으로 나오면, Agent가 그 문장만 보고 제한 아님 → 가능."""
    docs = plain_docs("대기업은 하도급 계획서를 제출합니다.")
    review = {LC: RestrictionResult(item="LARGE_COMPANY", restricted=False, reason="하도급 안내")}
    lc = row(run_self(draft(nc(LC)), docs, review), LC)
    assert lc.verdict is Verdict.ELIGIBLE and lc.signal_code == "가능-6" and "문장 1개를 검토" in lc.doc_text


def test_g11_sme_only_sentence_is_ineligible():
    """중소기업 한정 문장이 있으면 LG CNS는 참여 불가 (불가-3), 그 문장을 근거로 보여 준다."""
    docs = plain_docs("본 입찰은 중소기업ㆍ소상공인확인서를 소지한 자만 참여할 수 있습니다.")
    e = run_self(draft(nc(SME)), docs)
    sme = row(e, SME)
    assert sme.verdict is Verdict.INELIGIBLE and sme.signal_code == "불가-3"
    assert sme.evidence.file_id == "f2" and "확인서" in sme.evidence.quote
    assert e.overall is Overall.INELIGIBLE and "불가-3" in e.early_exit_reason


def test_g11_ambiguous_sentence_flagged_by_agent_stays_needs_check():
    docs = sme_clause_docs()
    sid = restriction_candidates(SME, docs)[0].sid
    review = {SME: RestrictionResult(item="SME_COMPETITION", restricted=True, sentence_id=sid)}
    assert row(run_self(draft(nc(SME)), docs, review), SME).verdict is Verdict.NEEDS_CHECK


def test_g11_needs_notice_document_rfp_optional():
    assert row(run_self(draft(nc(LC)), plain_docs()[1:]), LC).verdict is Verdict.NEEDS_CHECK  # 제안요청서만
    assert row(run_self(draft(nc(LC)), plain_docs()[:1]), LC).verdict is Verdict.ELIGIBLE  # 공고서만 (해양AI 같은 경우)


def test_g11_agent_ineligible_or_hold_signal_is_not_overridden():
    ine = cond(LC, "INELIGIBLE", ["불가-1"], src=S.SCREEN, fid=None, page=None, quote=None)
    assert row(run_self(draft(ine), plain_docs()), LC).verdict is Verdict.NEEDS_CHECK
    assert row(run_self(draft(nc(LC, ["보류-1"])), plain_docs()), LC).verdict is Verdict.NEEDS_CHECK


def test_g11_agent_absence_claim_is_rechecked_by_code():
    """Agent가 가능-6이라고 해도 문서에 제한 문장이 있으면 통과시키지 않는다."""
    c = cond(LC, "ELIGIBLE", ["가능-6"], fid="f1", page=1, quote=CLAUSE)
    assert row(run_self(draft(c), plain_docs()), LC).verdict is Verdict.ELIGIBLE
    docs = plain_docs("상호출자제한기업집단에 속하는 기업은 참여할 수 없습니다.")
    sid = restriction_candidates(LC, docs)[0].sid
    review = {LC: RestrictionResult(item="LARGE_COMPANY", restricted=True, sentence_id=sid)}
    assert row(run_self(draft(c), docs, review), LC).verdict is Verdict.NEEDS_CHECK


def test_restriction_candidates_split_sentences():
    docs = plain_docs("가. 대기업 참여 제한 없음. 나. 평가 방법은 별첨. ○ 중소기업 가점 2점")
    assert [c.text for c in restriction_candidates(LC, docs)] == ["대기업 참여 제한 없음."]
    assert [c.text for c in restriction_candidates(SME, docs)] == ["○ 중소기업 가점 2점"]


def test_g11_absence_rows_not_sent_back_for_rework():
    req = load_fixture_request("fx_kosaf_ismp")
    c = cond(LC, "ELIGIBLE", ["가능-6"], src=None, fid=None, page=None, quote=None)
    assert is_absence_claim(c)
    assert evidence_gaps(draft(c), req) == []


CHUNHAE_CLAUSE = ("입찰참가자격 가. 국가를 당사자로 하는 계약에 관한 법률 시행령 제12조 및 동시행규칙 제14조의 요건을 갖춘 업체 "
                  "라. 소프트웨어사업자[컴퓨터관련서비사업(업종코드:1468)]로 신고를 필한 업체 "
                  "마. 최근 3년 이내 시스템 구축 실적이 금120,000,000원 이상 있는 업체")


def test_g11_chunhae_certificate_in_document_list_is_not_restriction():
    """춘해 실제 공고: 참가자격(가~바)에 중소기업 한정이 없고, '4 입찰참가 등록 구비서류' 목록에만
    '입찰참가자격을 증명하는 서류[중소기업(소상공인) 확인서, … 등]'이 있다. Agent가 제한이라고 해도 코드가 가능으로 정한다."""
    mk = lambda fid, kind, text: ParsedDocument(  # noqa: E731
        file_id=fid, file_name=fid, kind=kind, parse_status=ParseStatus.SUCCESS, pages=[Page(page=1, text=text)])
    docs = [mk("f1", AttachmentKind.NOTICE_DOC, CHUNHAE_CLAUSE + " 4 입찰참가 등록 구비서류 § 입찰참가신청서 1부 "
               "§ 입찰참가자격을 증명하는 서류[중소기업(소상공인) 확인서, 입찰참가 자격 관련 인·허가증 등] 각 1부"),
            mk("f2", AttachmentKind.RFP, "사업 개요.")]
    sid = restriction_candidates(SME, docs)[0].sid
    wrong = {SME: RestrictionResult(item="SME_COMPETITION", restricted=True, sentence_id=sid, reason="확인서 필수")}
    sme = row(run_self(draft(nc(SME)), docs, wrong), SME)
    assert sme.verdict is Verdict.ELIGIBLE and sme.signal_code == "가능-7" and "입찰참가자격 조항" in sme.doc_text


def test_g11_restriction_in_rfp_clause_is_not_cleared():
    """유니버설 같은 경우: 공고서 조항엔 없어도 제안요청서의 참가자격 조항에 중소기업이 있으면 코드가 가능으로 정하지 않는다."""
    mk = lambda fid, kind, text: ParsedDocument(  # noqa: E731
        file_id=fid, file_name=fid, kind=kind, parse_status=ParseStatus.SUCCESS, pages=[Page(page=1, text=text)])
    docs = [mk("f1", AttachmentKind.NOTICE_DOC, CHUNHAE_CLAUSE),
            mk("f2", AttachmentKind.RFP, "입찰참가자격 가. 중소기업기본법 제2조에 따른 중소기업 또는 소상공인일 것")]
    assert row(run_self(draft(nc(SME)), docs), SME).verdict is Verdict.NEEDS_CHECK


def test_qualification_clause_is_extracted_from_notice():
    from agent.flow.guards import qualification_clause
    mk = lambda fid, kind, text: ParsedDocument(  # noqa: E731
        file_id=fid, file_name=fid, kind=kind, parse_status=ParseStatus.SUCCESS, pages=[Page(page=1, text=text)])
    docs = [mk("f2", AttachmentKind.RFP, "제안요청서 입찰참가자격 다른 내용"),
            mk("f1", AttachmentKind.NOTICE_DOC, "1. 입찰개요 ... 2. 입 찰 참 가 자 격\n가. 국가를 당사자로 하는 계약")]
    assert qualification_clause(docs).startswith("[f1] 입 찰 참 가 자 격 가. 국가를")
    from agent.flow.guards import qualification_cores
    cut = [ParsedDocument(file_id="f1", file_name="f1", kind=AttachmentKind.NOTICE_DOC, parse_status=ParseStatus.SUCCESS,
                          pages=[Page(page=1, text=CHUNHAE_CLAUSE + " 4 입찰참가 등록 구비서류 § 중소기업 확인서")])]
    assert "확인서" not in qualification_cores(cut)[0][1]  # 구비서류 목록은 조항이 아님


def test_g11_reservation_period_is_not_an_sme_sentence():
    """건강검진 실제 실행: '예약 집중 기간'이 '중기간'으로 잘못 뽑혔다."""
    docs = plain_docs("□ 예약 집중 기간 운영. ○ 중소기업 생산자금 신용대출 안내")
    assert [c.text for c in restriction_candidates(SME, docs)] == ["○ 중소기업 생산자금 신용대출 안내"]


def test_g11_agent_pick_unrelated_to_participation_is_not_a_restriction():
    """건강검진 실제 실행: Agent가 '중소기업 생산자금 신용대출 안내'를 제한 문장으로 골랐다 → 제한 근거 아님, 가능."""
    docs = sme_clause_docs("※ 중소기업 생산자금 신용대출 안내 공공구매론은 중소벤처기업부 주관으로 생산자금을 지원합니다.")
    docs[0] = docs[0].model_copy(update={"pages": [Page(page=1, text="입찰참가자격 1. 소프트웨어사업자 신고 2. 중소기업 우대. "
                                                       "※ 중소기업 생산자금 신용대출 안내 공공구매론은 중소벤처기업부 주관으로 생산자금을 지원합니다.")]})
    sid = next(c.sid for c in restriction_candidates(SME, docs) if "대출" in c.text)
    review = {SME: RestrictionResult(item="SME_COMPETITION", restricted=True, sentence_id=sid, reason="대출 안내")}
    sme = row(run_self(draft(nc(SME)), docs, review), SME)
    assert sme.verdict is Verdict.ELIGIBLE and "무관한 안내 문장" in sme.doc_text


# 중소기업 한정 근접 규칙 (2026-11-23 확정): '중소기업|소상공인' 뒤 10글자 안 끝말, 부정형·'중견'은 제외
from agent.flow.guards import Candidate, has_hard_restriction  # noqa: E402


def sme_hard(text):
    return has_hard_restriction(SME, [Candidate(sid="S1", file_id="f1", page=1, text=text, kind=AttachmentKind.NOTICE_DOC)])


def test_sme_marker_skips_management_certificate_limited_field():
    # R26BK01439676 f4 p.14: 원본 '로 한정' 단순 포함에 걸리던 오탐
    assert not sme_hard(
        "「소프트웨어진흥법」 제58조에 따라 발급된 소프트웨어사업자 일반 현황 관리확인서(사업분야가 "
        "“컴퓨터관련 서비스사업” 또는 “패키지소프트웨어 개발·공급사업” 으로 한정)를 소지한 자 "
        "ㅇ 본 사업은 「소프트웨어 진흥법」 제48조에 따른 중소기업 사업참여 지원 예외"
    )


def test_sme_marker_detects_limited_to_sme():
    assert sme_hard("「중소 소프트웨어사업자의 사업 참여 지원에 관한 지침」 제2조에 따라 입찰참가자격을 중소기업으로 제한함")


def test_sme_marker_skips_evaluation_rule_sentence():
    # R26BK01547046 공고서 p.3: 신인도 평가 안내. '중소기업자간'이 들어 있어도 참가 제한이 아님
    assert not sme_hard("※ 중소기업으로 입찰참가 제한하거나 중소기업자간 경쟁제품의 경우 신인도 평가를 적용하지 않으며, "
                        "신인도를 적용하는 경우도 평가 반영 관련 증빙불비로 인한 평가제외 책임은 업체에게 있습니다.")


def test_sme_marker_skips_negated_limit():
    assert not sme_hard("본 입찰은 참가자격을 중소기업으로 제한하지 않음")


def test_sme_marker_skips_sme_and_midsize_only():
    assert not sme_hard("(중소기업 및 중견기업만 입찰참가 가능)")


def test_sme_marker_skips_amount_words_beyond_ten_chars():
    # '미만 입찰'·'5억만 참가'의 '만' 끝말이 10글자 밖이면 걸리지 않음
    assert not sme_hard("중소기업 확인서 제출 대상은 추정가격 10억원 미만 입찰 건입니다")
    assert not sme_hard("중소기업 지원 대상 사업비 총 25억만 참가 신청 시 확인합니다")


def test_sme_marker_skips_certificate_notice_beyond_ten_chars():
    assert not sme_hard("중소기업·소상공인 확인서를 제출하여야 하며, 가점은 확인서를 발급받지 못한 업체에 한함")
