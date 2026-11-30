from datetime import date

from agent.knowledge.loader import get_knowledge


def test_counts_match_research_files():
    k = get_knowledge()
    assert len(k.signals) == 15  # 가능-6·7 (제한 문구 없음) 추가
    assert {s.code for s in k.signals} >= {"가능-1", "불가-4", "불가-5", "보류-3"}
    assert len(k.eligibility_cautions) == 10
    assert len(k.eligibility_cases) == 31
    assert [c.criterion_id for c in k.criteria] == ["C1", "C2", "C3", "C4", "C5"]
    assert len(k.fitness_rules) == 4
    assert len(k.project_cases) == 18


def test_signal_codes_split_and_few_samples():
    k = get_knowledge()
    forecast = [c for c in k.eligibility_cases if c.bid_no == "R26BK01284664"][0]
    assert forecast.signal_codes == ["불가-1", "불가-2"]
    assert forecast.is_reissue is False
    assert k.criteria[0].few_samples is True  # 사법·수사 (사례 적음)
    assert k.criteria[1].few_samples is False


def test_project_case_bid_nos_parsed_from_history():
    k = get_knowledge()
    forecast = [p for p in k.project_cases if p.name == "2026년 예보시스템 개선"][0]
    assert forecast.bid_nos == ["R26BK01284664", "R26BK01353779", "R26BK01404313", "R26BK01441309"]
    assert forecast.first_posted == date(2026, 1, 20)
    assert forecast.lg_bid is True
