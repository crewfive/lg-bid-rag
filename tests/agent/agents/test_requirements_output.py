from agent.agents.requirements.output import RequirementsDraft

BASE = {k: {"text": "기재 없음"} for k in ("scope", "period", "staffing", "track_record", "evaluation", "cautions")}


def test_budget_given_as_plain_number_is_accepted():
    """춘해 실제 실행: LLM이 budget을 120000000(숫자)으로 내서 분석 전체가 실패했다."""
    d = RequirementsDraft.model_validate({**BASE, "budget": 120000000})
    assert d.budget.amount == 120_000_000
    assert RequirementsDraft.model_validate({**BASE, "budget": "120,000,000원"}).budget.amount == 120_000_000
    assert RequirementsDraft.model_validate({**BASE, "budget": None}).budget.amount is None


def test_text_fields_given_as_plain_string_are_accepted():
    d = RequirementsDraft.model_validate({**BASE, "scope": "플랫폼 구축", "budget": {"amount": 1}})
    assert d.scope.text == "플랫폼 구축"
