import pytest

from rag.workflow import build_graph


@pytest.mark.parametrize(
    ("overall", "step", "status"),
    [
        ("ELIGIBLE", "rfp_analysis", "RUNNING"),
        ("INELIGIBLE", "early_exit", "EARLY_EXIT"),
        ("NEEDS_CHECK", "waiting_human", "WAITING_HUMAN"),
    ],
)
def test_branch_records_state(overall, step, status):
    eligibility = {
        "overall": overall,
        "early_exit_reason": "종료 사유",
        "waiting_reason": "확인 사유",
    }
    result = build_graph().invoke({"eligibility": eligibility})

    assert result["eligibility"] == eligibility
    assert result["workflow_step"] == step
    assert result["status"] == status
    if overall == "ELIGIBLE":
        assert "reason_summary" not in result
    elif overall == "INELIGIBLE":
        assert result["reason_summary"] == "종료 사유"
    else:
        assert result["reason_summary"] == "확인 사유"


@pytest.mark.parametrize(
    ("overall", "other_reason"),
    [
        ("INELIGIBLE", "waiting_reason"),
        ("NEEDS_CHECK", "early_exit_reason"),
    ],
)
def test_branch_does_not_copy_other_branch_reason(overall, other_reason):
    result = build_graph().invoke({"eligibility": {"overall": overall, other_reason: "다른 분기 사유"}})
    assert "reason_summary" not in result


def test_unknown_overall_does_not_route():
    with pytest.raises(ValueError, match="Eligibility.overall"):
        build_graph().invoke({"eligibility": {"overall": "UNKNOWN"}})
