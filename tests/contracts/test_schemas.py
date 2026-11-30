import pytest
from pydantic import ValidationError

from contracts.schemas import AnalysisResult, AnalyzeRequest, ScreenValue, Status
from tests.helpers import load


def test_analyze_request_sample_loads():
    req = AnalyzeRequest.model_validate(load("analyze_request.json"))
    assert req.screen_values.industry_restriction is ScreenValue.SEE_NOTICE


def test_analysis_result_sample_roundtrip():
    res = AnalysisResult.model_validate(load("analysis_result_done.json"))
    assert res.status is Status.DONE
    dumped = res.model_dump(mode="json")
    assert AnalysisResult.model_validate(dumped).model_dump(mode="json") == dumped


def test_empty_and_no_field_are_not_no():
    data = load("analyze_request.json")
    data["screen_values"]["large_company_allowed"] = "EMPTY"
    req = AnalyzeRequest.model_validate(data)
    assert req.screen_values.large_company_allowed is ScreenValue.EMPTY
    assert req.screen_values.large_company_allowed != ScreenValue.NO


def test_unknown_enum_rejected():
    data = load("analyze_request.json")
    data["notice"]["notice_kind"] = "UNKNOWN"
    with pytest.raises(ValidationError):
        AnalyzeRequest.model_validate(data)
