"""LLM이 enum 밖의 값을 내도 예외 없이 안전한 기본값으로 바뀌는지."""

from agent.agents.eligibility.output import DraftCondition
from agent.agents.fitness.output import DraftCriterion, FitnessDraft
from agent.agents.requirements.output import RequirementsDraft
from agent.agents.verifier.output import VerifyResult
from contracts.schemas import ConditionItem, CriterionResult


def test_unknown_condition_item_and_verdict():
    c = DraftCondition.model_validate({"item": "SW_PROJECT", "verdict": "PENDING", "evidence": {"source": "WEB"}})
    assert c.item is ConditionItem.OTHER and c.item_label == "SW_PROJECT"
    assert c.verdict == "NEEDS_CHECK" and c.evidence.source is None


def test_unknown_criterion_and_verify():
    def result(v):
        return DraftCriterion.model_validate({"criterion_id": "C1", "result": v, "basis": "x"}).result

    # 적합도 기준은 충족/미충족뿐: 확인 필요·알 수 없는 값은 미충족
    assert result("PARTIAL") is result("NEEDS_CHECK") is CriterionResult.NOT_MET
    assert result("MET") is CriterionResult.MET
    assert VerifyResult.model_validate({"key": "k", "result": "OK"}).result == "INSUFFICIENT"
    # LLM이 등급을 내도 무시한다 (등급은 코드가 점수로 정함)
    f = FitnessDraft.model_validate({"opinion": "VERY_HIGH", "opinion_summary": "x", "criteria": []})
    assert not hasattr(f, "opinion")


def test_unknown_domain_dropped():
    t = {"text": "x"}
    r = RequirementsDraft.model_validate({
        "scope": t, "period": t, "budget": {}, "staffing": t, "track_record": t, "evaluation": t, "cautions": t,
        "domains": [{"domain": "AI_INTELLIGENT", "basis": "AI"}, {"domain": "GAME", "basis": "?"}],
    })
    assert [d.domain.value for d in r.domains] == ["AI_INTELLIGENT"]
