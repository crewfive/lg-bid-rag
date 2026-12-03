"""담당자에게 보이는 문장: 적합도 요약은 점수 근거(코드), 근거 확인 질문에는 LLM 재작업 지시를 넣지 않는다."""

from agent.flow.assemble import score_summary
from agent.flow.score import CRITERION_RULES, compute_score
from contracts.schemas import CountPair, CriterionResult, CriterionResultItem, History, SimilarProjects
from tests.helpers import run_done

R = CriterionResult


def test_score_summary_explains_grade_with_points_and_history():
    names = list(CRITERION_RULES)  # 사법, 사업금액, SW 아닌 용역, AI(0점), 계획수립
    items = [CriterionResultItem(criterion_id=f"C{i}", criterion=n, result=r, basis="b")
             for i, (n, r) in enumerate(zip(names, [R.NOT_MET, R.MET, R.NOT_MET, R.MET, R.MET]), start=1)]
    h = History(sample_size=3, similar_projects=SimilarProjects(bid_count=0, win_count=0, notice_count=3, label="x 외 2건"))
    text = score_summary(compute_score(items, h, provisional=False))
    assert text.startswith("44.4점 · 충족 사업금액 20억 이상(20), AI·지능형 분야(0), ISP·ISMP 계획수립(20)")
    assert "미충족 사법·수사 분야(0), SW가 아닌 용역(0)" in text
    assert text.endswith("과거 이력 0/20점(유사 공고 3건 중 LG 응찰 0건)")


async def test_quote_failure_question_has_no_llm_instruction():
    res, _, _ = await run_done(verify_fail_keys=("scope",), verify_fail_times=9)
    texts = [q.question for q in res.questions if q.source_item == "scope"]
    assert texts and all("인용할 것" not in t and "'scope'" not in t for t in texts)
    assert "사업 범위" in texts[0]
