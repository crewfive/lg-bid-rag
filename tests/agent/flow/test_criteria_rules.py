from datetime import datetime

import pytest

from agent.flow.criteria_rules import judge_by_rules
from agent.knowledge.loader import get_knowledge
from contracts.schemas import Budget, CriterionResult, Notice, NoticeKind, NoticeType, RfpSummary, TextItem

R = CriterionResult
CASES = get_knowledge().project_cases


def _notice(name, amount_eok=None, org="기관", item=None):
    return Notice(bid_no="R1", name=name, org=org, notice_kind=list(NoticeKind)[0], notice_type=list(NoticeType)[0],
                  amount=None if amount_eok is None else round(amount_eok * 100_000_000), posted_at=datetime(2026, 1, 1),
                  item_name=item)


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_rules_match_criteria_sheet_cases(case):
    j = judge_by_rules(_notice(case.name, case.amount_eok, case.org), None)
    assert (j["사법·수사 분야"].result is R.MET) == case.judicial
    assert (j["AI·지능형 분야"].result is R.MET) == case.ai
    assert (j["사업금액 20억 이상"].result is R.MET) == (case.amount_eok >= 20)
    assert (j["ISP·ISMP 계획수립"].result is R.MET) == (not case.isp or case.amount_eok >= 10)


def test_supreme_court_non_judicial_project_is_not_judicial():
    assert judge_by_rules(_notice("2026년 전자소송 등 전자지불대행서비스", 80, "대법원"), None)["사법·수사 분야"].result is R.NOT_MET


def test_amount_falls_back_to_rfp_then_left_to_llm():
    nd = TextItem(text="기재 없음")
    rfp = RfpSummary(scope=nd, period=nd, budget=Budget(amount=25 * 100_000_000), staffing=nd, track_record=nd,
                     evaluation=nd, cautions=nd)
    j = judge_by_rules(_notice("통합 ISP 수립"), rfp)
    assert j["사업금액 20억 이상"].result is R.MET and "제안요청서" in j["사업금액 20억 이상"].basis
    assert j["ISP·ISMP 계획수립"].result is R.MET
    j = judge_by_rules(_notice("통합 ISP 수립"), None)
    assert "사업금액 20억 이상" not in j and "ISP·ISMP 계획수립" not in j  # 금액 없음 → LLM 판정
    assert judge_by_rules(_notice("시스템 구축"), None)["ISP·ISMP 계획수립"].result is R.MET  # 계획수립 아님은 금액 불필요


def test_ai_keyword_not_matched_inside_english_word():
    assert judge_by_rules(_notice("MAIL 시스템 DISPLAY 구축"), None)["AI·지능형 분야"].result is R.NOT_MET
    assert judge_by_rules(_notice("MAIL 시스템 DISPLAY 구축"), None)["ISP·ISMP 계획수립"].result is R.MET


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_non_sw_by_item_name_matches_criteria_sheet(case):
    """세부품명 목록에 있는 품명은 기준표 'SW 아님' 칸과 같게, 목록에 없는 품명은 LLM 판정으로 남긴다."""
    j = judge_by_rules(_notice(case.name, case.amount_eok, case.org, case.item), None)
    if case.item == "기타사업지원서비스":
        assert "SW가 아닌 용역" not in j
    else:
        assert (j["SW가 아닌 용역"].result is R.MET) == case.non_sw
        assert "(코드 판정)" in j["SW가 아닌 용역"].basis


def test_non_sw_left_to_llm_without_item_name():
    assert "SW가 아닌 용역" not in judge_by_rules(_notice("시스템 구축"), None)
    assert "SW가 아닌 용역" not in judge_by_rules(_notice("시스템 구축", item="처음보는서비스"), None)


def test_forecast_and_warrant_are_sw_projects():
    """5주차 문제 사례: 예보시스템·전자영장을 'SW가 아닌 용역'으로 잘못 판정하던 것."""
    for name in ("2026년 예보시스템 개선", "전송형 전자영장 집행시스템 구축사업"):
        assert judge_by_rules(_notice(name, 25, item="정보시스템개발서비스"), None)["SW가 아닌 용역"].result is R.NOT_MET
    assert judge_by_rules(_notice("PMO 용역", 25, item="정보화프로젝트관리서비스(PMO)"), None)["SW가 아닌 용역"].result is R.NOT_MET


def _cat_notice(item, category):
    n = _notice("공고", 1.2, item=item)
    return n.model_copy(update={"item_category": category})


def test_non_sw_by_category():
    """춘해처럼 품명 목록에 없어도 대분류가 ICT 서비스면 SW 사업 (AI가 'SW 아닌 용역'으로 오판하던 경우)."""
    j = judge_by_rules(_cat_notice("인터넷지원개발서비스", "ICT 서비스"), None)["SW가 아닌 용역"]
    assert j.result is R.NOT_MET and "대분류 ICT 서비스" in j.basis
    assert judge_by_rules(_cat_notice("정보통신감리용역", "기술용역"), None)["SW가 아닌 용역"].result is R.NOT_MET
    assert judge_by_rules(_cat_notice("시장및여론조사서비스", "연구조사서비스"), None)["SW가 아닌 용역"].result is R.MET
    assert "SW가 아닌 용역" not in judge_by_rules(_cat_notice("기타사업지원서비스", "행사관리 및 기타 사업 지원서비스 "), None)
    assert "SW가 아닌 용역" not in judge_by_rules(_cat_notice("처음보는서비스", None), None)


def test_non_sw_falls_back_to_eligibility_judgement():
    """세부품명으로 못 정하면 적합도 LLM이 다시 판단하지 않고 자격 확인 Agent의 SW 사업 판단을 쓴다. 세부품명이 우선."""
    mixed = _cat_notice("기타사업지원서비스", "행사관리 및 기타 사업 지원서비스 ")
    j = judge_by_rules(mixed, None, is_sw_project=True, sw_basis="ISMP 수립")["SW가 아닌 용역"]
    assert j.result is R.NOT_MET and "자격 확인 Agent" in j.basis
    assert judge_by_rules(mixed, None, is_sw_project=False)["SW가 아닌 용역"].result is R.MET
    ict = _cat_notice("인터넷지원개발서비스", "ICT 서비스")
    assert judge_by_rules(ict, None, is_sw_project=False)["SW가 아닌 용역"].result is R.NOT_MET


# ---------------------------------------------------------------- 부가세 포함 금액

AMOUNT, PLAN = "사업금액 20억 이상", "ISP·ISMP 계획수립"


def _money(name, amount, vat):
    return _notice(name).model_copy(update={"amount": amount, "vat": vat})


def _rfp(amount, vat_included=True):
    nd = TextItem(text="기재 없음")
    return RfpSummary(scope=nd, period=nd, budget=Budget(amount=amount, vat_included=vat_included), staffing=nd,
                      track_record=nd, evaluation=nd, cautions=nd)


def test_amount_uses_estimated_price_plus_vat():
    """추정가격 19.1억 + 부가세 1.9억 = 21억 → 20억 이상"""
    j = judge_by_rules(_money("시스템 구축", 1_909_090_909, 190_909_091), None)[AMOUNT]
    assert j.result is R.MET and j.basis == "공고 사업금액(추정가격+부가세) 21.0억 ≥ 20억 (코드 판정)"


def test_amount_without_vat_uses_estimated_price_and_marks_unknown():
    # 운영에서는 이때 rfp.budget도 추정가격(부가세 제외)이다. 다른 값이 들어 있어도 쓰지 않는다
    for rfp in (None, _rfp(1_909_090_909, vat_included=False), _rfp(2_100_000_000)):
        j = judge_by_rules(_money("시스템 구축", 1_909_090_909, None), rfp)[AMOUNT]
        assert j.result is R.NOT_MET and j.basis == "공고 추정가격 19.1억 < 20억 (부가세 미확인) (코드 판정)"


def test_zero_vat_is_a_known_value():
    j = judge_by_rules(_money("시스템 구축", 1_573_192_000, 0), None)[AMOUNT]
    assert j.result is R.NOT_MET and "부가세 미확인" not in j.basis


def test_amount_without_both_uses_rfp_amount_or_is_left_to_llm():
    j = judge_by_rules(_money("통합 ISP 수립", None, None), _rfp(2_100_000_000))
    assert j[AMOUNT].result is R.MET and j[AMOUNT].basis == "제안요청서 사업금액 21.0억 ≥ 20억 (코드 판정)"
    assert j[PLAN].result is R.MET
    j = judge_by_rules(_money("통합 ISP 수립", None, None), _rfp(None))
    assert AMOUNT not in j and PLAN not in j


@pytest.mark.parametrize("criterion,limit", [(AMOUNT, 2_000_000_000), (PLAN, 1_000_000_000)])
def test_amount_boundaries_include_vat(criterion, limit):
    vat = limit // 11
    at = judge_by_rules(_money("통합 ISP 수립", limit - vat, vat), None)[criterion]
    below = judge_by_rules(_money("통합 ISP 수립", limit - vat - 1, vat), None)[criterion]
    no_vat = judge_by_rules(_money("통합 ISP 수립", limit - vat, None), None)[criterion]
    assert at.result is R.MET and below.result is R.NOT_MET
    assert no_vat.result is R.NOT_MET and "부가세 미확인" in no_vat.basis
    assert all("(코드 판정)" in x.basis for x in (at, below, no_vat))  # 화면의 '근거 보기' 버튼 조건


def test_runner_marks_vat_unknown_only_on_llm_judged_amount_criteria(monkeypatch):
    from agent.agents import runner as runner_mod
    from agent.agents.fitness.output import DraftCriterion, FitnessDraft

    knowledge = get_knowledge()
    ids = {c.name: c.criterion_id for c in knowledge.criteria}

    def review(decided):
        draft = FitnessDraft(opinion_summary="요약", criteria=[
            DraftCriterion(criterion_id=i, result=R.NOT_MET, basis="금액을 찾지 못함") for i in ids.values()])
        monkeypatch.setattr(runner_mod, "_kickoff", lambda build, output: draft)  # LLM을 부르지 않음
        out = runner_mod.CrewAgentRunner().review_fitness(knowledge=knowledge, decided=decided)
        by_id = {d.criterion_id: d.basis for d in out.criteria}
        return {name for name, i in ids.items() if by_id[i] == "금액을 찾지 못함 (부가세 미확인)"}

    # 금액이 전혀 없음 → 금액 기준 둘 다 LLM 판정. 다른 LLM 판정(SW가 아닌 용역)에는 붙지 않는다
    assert review(judge_by_rules(_money("통합 ISP 수립", None, None), None)) == {AMOUNT, PLAN}
    # 계획수립 사업이 아니면 ISP 기준은 금액 없이 코드가 판정한다
    assert review(judge_by_rules(_money("시스템 구축", None, None), None)) == {AMOUNT}
