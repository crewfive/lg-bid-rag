"""Stage entry inputs reuse only the sections retained by the existing service."""

import pytest

from contracts.schemas import (
    AnalysisResult, Budget, Eligibility, Overall, Question, RfpSummary, Stage, Status, TextItem,
)
from rag.workflow import build_initial_state
from rag.workflow.graph import _route_entry
from tests.fixtures import load_fixture_request


def previous_result(request, *, eligibility=None, rfp_summary=None):
    return AnalysisResult(
        notice_id=request.notice_id, status=Status.DONE, stage=Stage.FITNESS,
        eligibility=eligibility, rfp_summary=rfp_summary,
        questions=[Question(question_id="q1", question="이전 질문", source_item="scope")],
    )


def summary():
    absent = TextItem(text="기재 없음")
    return RfpSummary(scope=TextItem(text="기존 과업"), period=absent, budget=Budget(),
                      staffing=absent, track_record=absent, evaluation=absent, cautions=absent)


def test_first_analysis_has_only_fresh_entry_inputs():
    request = load_fixture_request("fx_forecast_reissue")

    state = build_initial_state(request)

    assert state == {"request": request, "entry_stage": Stage.ELIGIBILITY, "human_notes": []}
    assert _route_entry(state) == "r1_qualification"


def test_hitl_continuation_uses_reviewed_eligibility_and_copies_notes():
    request = load_fixture_request("fx_forecast_reissue")
    prior = previous_result(request, eligibility=Eligibility(overall=Overall.NEEDS_CHECK))
    reviewed = Eligibility(overall=Overall.ELIGIBLE)
    notes = ["담당자 자격 확인: 공고서 확인"]

    state = build_initial_state(request, entry_stage=Stage.RFP_ANALYSIS,
                                previous_result=prior, eligibility=reviewed, human_notes=notes)
    notes.append("나중에 추가")

    assert state == {"request": request, "entry_stage": Stage.RFP_ANALYSIS,
                     "eligibility": reviewed.model_dump(mode="json"),
                     "human_notes": ["담당자 자격 확인: 공고서 확인"]}
    assert _route_entry(state) == "r1_rfp_index"


def test_eligibility_reanalysis_discards_previous_sections():
    request = load_fixture_request("fx_forecast_reissue")
    prior = previous_result(request, eligibility=Eligibility(overall=Overall.ELIGIBLE),
                            rfp_summary=summary())

    state = build_initial_state(request, entry_stage=Stage.ELIGIBILITY,
                                previous_result=prior, human_notes=["재분석 요청 사유: 자격 재확인"])

    assert state == {"request": request, "entry_stage": Stage.ELIGIBILITY,
                     "human_notes": ["재분석 요청 사유: 자격 재확인"]}
    assert _route_entry(state) == "r1_qualification"


def test_rfp_reanalysis_keeps_only_previous_eligibility():
    request = load_fixture_request("fx_forecast_reissue")
    eligibility = Eligibility(overall=Overall.ELIGIBLE)
    prior = previous_result(request, eligibility=eligibility, rfp_summary=summary())

    state = build_initial_state(request, entry_stage=Stage.RFP_ANALYSIS,
                                previous_result=prior, human_notes=["재분석 요청 사유: 범위 재확인"])

    assert state == {"request": request, "entry_stage": Stage.RFP_ANALYSIS,
                     "eligibility": eligibility.model_dump(mode="json"),
                     "human_notes": ["재분석 요청 사유: 범위 재확인"]}
    assert _route_entry(state) == "r1_rfp_index"


def test_fitness_reanalysis_keeps_previous_eligibility_and_rfp_summary():
    request = load_fixture_request("fx_forecast_reissue")
    eligibility = Eligibility(overall=Overall.NEEDS_CHECK, unconfirmed=True)
    rfp_summary = summary()
    prior = previous_result(request, eligibility=eligibility, rfp_summary=rfp_summary)

    state = build_initial_state(request, entry_stage=Stage.FITNESS,
                                previous_result=prior, human_notes=["재분석 요청 사유: 경쟁사 확인"])

    assert state == {"request": request, "entry_stage": Stage.FITNESS,
                     "eligibility": eligibility.model_dump(mode="json"),
                     "rfp_summary": rfp_summary,
                     "human_notes": ["재분석 요청 사유: 경쟁사 확인"]}
    assert _route_entry(state) == "r2_candidates"


@pytest.mark.parametrize("stage,prior", [
    (Stage.RFP_ANALYSIS, None),
    (Stage.RFP_ANALYSIS, Eligibility(overall=Overall.NEEDS_CHECK)),
    (Stage.FITNESS, None),
])
def test_later_entry_rejects_missing_or_ineligible_previous_eligibility(stage, prior):
    request = load_fixture_request("fx_forecast_reissue")
    with pytest.raises(ValueError, match="eligibility"):
        build_initial_state(request, entry_stage=stage,
                            previous_result=previous_result(request, eligibility=prior,
                                                            rfp_summary=summary()))


def test_fitness_entry_requires_previous_rfp_summary():
    request = load_fixture_request("fx_forecast_reissue")
    with pytest.raises(ValueError, match="rfp_summary"):
        build_initial_state(request, entry_stage=Stage.FITNESS,
                            previous_result=previous_result(
                                request, eligibility=Eligibility(overall=Overall.ELIGIBLE)))


@pytest.mark.parametrize("kwargs", [
    {"entry_stage": "UNKNOWN"},
    {"human_notes": "not a list"},
    {"human_notes": [None]},
    {"previous_result": {}},
])
def test_rejects_invalid_contract_inputs(kwargs):
    with pytest.raises(ValueError):
        build_initial_state(load_fixture_request("fx_forecast_reissue"), **kwargs)
