from agent.flow.score import CRITERION_RULES, MIN_SAMPLES, compute_score, grade
from agent.knowledge.loader import get_knowledge
from contracts.schemas import (
    CountPair,
    CriterionResult,
    CriterionResultItem,
    FitnessOpinion,
    History,
    SimilarProjects,
)

R = CriterionResult


def _criteria(*results):
    names = list(CRITERION_RULES)
    return [CriterionResultItem(criterion_id=f"C{i}", criterion=n, result=r, basis="b")
            for i, (n, r) in enumerate(zip(names, results), start=1)]


def _full_history():
    return History(sample_size=4, same_org=CountPair(bid_count=2, win_count=1, notice_count=3),
                   similar_projects=SimilarProjects(bid_count=3, win_count=2, notice_count=4, label="x 외 3건"))


def test_rules_cover_criteria_sheet_and_weights_sum_to_100():
    k = get_knowledge()
    assert {c.name for c in k.criteria} == set(CRITERION_RULES)
    assert sum(r.max for r in CRITERION_RULES.values()) == 80  # A:B = 8:2 (12-03 합의, C 경쟁 강도 제거)
    assert CRITERION_RULES["AI·지능형 분야"].max == 0  # 응찰 확률 차이가 없어 참고 표시만


def test_full_data_score():
    # 사법 O, 금액 O, SW 아님 X, AI O(0점), 계획수립 O
    s = compute_score(_criteria(R.MET, R.MET, R.NOT_MET, R.MET, R.MET), _full_history(), provisional=False)
    assert s.fitness.score == 20 * 3
    assert s.history.score == 10 + 7.5  # 동일 기관 응찰 있음 10, 유사 4건 중 3건 응찰 → 7.5
    assert s.total == 77.5 and s.excluded_max == 0


def test_needs_check_or_missing_criterion_scores_zero():
    s = compute_score(_criteria(R.MET, R.NEEDS_CHECK), _full_history(), provisional=False)
    assert [i.result for i in s.fitness.items] == [R.MET] + [R.NOT_MET] * 4
    assert s.fitness.score == 20


def test_same_org_without_bid_scores_zero():
    h = _full_history().model_copy(update={"same_org": CountPair(bid_count=0, win_count=0, notice_count=3)})
    s = compute_score(_criteria(*[R.MET] * 5), h, provisional=False)
    assert s.history.items[0].score == 0


def test_few_samples_are_no_data_and_rescaled():
    s = compute_score(_criteria(*[R.MET] * 5), History(), provisional=True)
    assert s.history.no_data and s.history.score is None
    assert s.excluded_max == 20
    assert s.total == 100.0 and s.provisional


def test_three_criteria_without_history_is_high():
    # 과거 데이터가 없을 때 기준 3개 충족 → 60/80 = 75점 높음 (등급 기준과 같은 계산. 70점 배점 때와 같은 환산값)
    s = compute_score(_criteria(R.MET, R.MET, R.MET, R.NOT_MET, R.NOT_MET), History(), provisional=False)
    assert s.total == 75.0 and grade(s.total) is FitnessOpinion.HIGH


def test_same_org_below_min_samples_is_no_data():
    h = _full_history().model_copy(update={"same_org": CountPair(bid_count=1, win_count=1, notice_count=MIN_SAMPLES - 1)})
    s = compute_score(_criteria(*[R.MET] * 5), h, provisional=False)
    assert s.history.items[0].no_data and s.history.score == 7.5


def test_grade_thresholds():
    G = FitnessOpinion
    assert [grade(v) for v in (100, 75, 74.9, 50, 49.9, 0)] == [G.HIGH, G.HIGH, G.MEDIUM, G.MEDIUM, G.LOW, G.LOW]
    assert grade(None) is G.MEDIUM
