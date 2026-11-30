"""적합도 검토 Agent."""

from __future__ import annotations

from string import Template

from crewai import Agent, Crew, Process, Task

from agent.agents.base import build_llm, human_notes_text, notice_values
from agent.agents.fitness.output import FitnessDraft
from agent.flow.criteria_rules import RuleJudgement
from agent.flow.score import met_rule
from agent.knowledge.models import FitnessCriterion, Knowledge, ProjectCase
from agent.sources.bid_results import BidResult
from contracts.schemas import AnalyzeRequest, Competition, Eligibility, History, RfpSummary


def _requirements(r: RfpSummary) -> str:
    def ev(e):
        return f" [{e.label}{'' if e.verified else ', 근거 미검증'}]" if e else ""

    lines = [
        f"- 사업 범위: {r.scope.text}{ev(r.scope.evidence)}",
        f"- 사업 기간: {r.period.text}{ev(r.period.evidence)}",
        f"- 사업 금액: {r.budget.amount}{ev(r.budget.evidence)}",
        f"- 요구 인력: {r.staffing.text}{ev(r.staffing.evidence)}",
        f"- 요구 실적: {r.track_record.text}{ev(r.track_record.evidence)}",
        f"- 평가 기준: {r.evaluation.text}{ev(r.evaluation.evidence)}",
        f"- 주의 조항: {r.cautions.text}{ev(r.cautions.evidence)}",
        f"- 분야: {', '.join(d.value for d in r.domains) or '없음'}",
    ]
    return "\n".join(lines)


def _eligibility(e: Eligibility) -> str:
    checks = [c.item_label for c in e.conditions if c.verdict.value == "NEEDS_CHECK"]
    s = f"{e.overall.value}"
    if checks:
        s += f" (확인 필요 항목: {', '.join(checks)})"
    if e.human_review:
        s += f" / 담당자 판정 {e.human_review.verdict.value}: {e.human_review.reason or ''}"
    return s


def _cases(cases: list[ProjectCase]) -> str:
    return "\n".join(
        f"- {c.bid_nos[0] if c.bid_nos else '-'} | {c.name} | {c.org} | {c.amount_eok}억 | 분야: {c.domains_label} | "
        f"LG 결과: {c.lg_result} ({c.win_method}) | 최종 낙찰자: {c.final_winner}"
        for c in cases
    ) or "- (참고 사례 없음)"


def _aggregates(h: History, c: Competition) -> str:
    if h.sample_size == 0 and c.sample_size == 0 and c.incumbent is None:
        return "- 유사 공고 없음 (표본 0건) → 과거 이력·경쟁 강도는 판단 근거로 쓰지 말 것"
    lines = [f"- 유사 공고 표본: {h.sample_size}건 ({h.basis or ''})"]
    if h.same_org:
        lines.append(f"- 동일 수요기관: LG 응찰 {h.same_org.bid_count}건, 낙찰 {h.same_org.win_count}건")
    if h.similar_projects:
        lines.append(f"- 유사 공고: LG 응찰 {h.similar_projects.bid_count}건, 낙찰 {h.similar_projects.win_count}건 ({h.similar_projects.label})")
    if c.avg_bidders is not None:
        lines.append(f"- 평균 응찰 업체 수: {c.avg_bidders} (표본 {c.sample_size}건), 주요 경쟁사: {', '.join(c.top_competitors or [])}")
    if c.incumbent:
        lines.append(f"- 직전 사업 낙찰자: {c.incumbent.name} ({'LG CNS' if c.incumbent.is_us else '타사'}, {c.incumbent.prev_bid_no})")
    return "\n".join(lines)


def _similar(similar: list[tuple[BidResult, str]], references: dict[str, str] | None = None) -> str:
    """references: R2 선정 공고의 검수된 분야 참고(공고번호별). 있을 때만 붙인다(없으면 원본과 같음)."""
    references = references or {}
    return "\n".join(
        f"- {r.bid_no} | {r.name} | {r.org} | {r.outcome}{f' (낙찰: {r.winner})' if r.winner else ''} | 고른 이유: {why}"
        + (f" | 과거 분야 분류(참고값, 현재 공고 판단 아님): {references[r.bid_no]}" if r.bid_no in references else "")
        for r, why in similar
    ) or "- 없음 → similar_cases는 빈 배열"


def _criterion_line(c: FitnessCriterion, decided: RuleJudgement | None) -> str:
    s = f"- {c.criterion_id} {c.name}: LG 응찰 사업 중 {c.bid_ratio}, 응찰 안 한 사업 중 {c.no_bid_ratio}. 쓰는 법: {c.how_to_use}"
    if decided:  # 코드가 공고 정보로 판정한 기준은 LLM이 다시 판정하지 않는다
        return s + f" / 코드 판정 완료 {decided.result.value}: {decided.basis} → criteria에 넣지 않음"
    return s + (f" / 충족 정의: {rule}" if (rule := met_rule(c.name)) else "")


ROLE = "참여 적합도 검토자"
GOAL = "기준표_2026 적합도 기준마다 충족/미충족을 판정하고 유사 사례로 근거를 낸다. 등급은 코드가 점수로 정한다. 공고를 거르지 않는다"


def task_description(
    *, request: AnalyzeRequest, requirements: RfpSummary, eligibility: Eligibility, knowledge: Knowledge,
    cases: list[ProjectCase], history: History, competition: Competition, human_notes: list[str],
    decided: dict[str, RuleJudgement] | None = None, similar: list[tuple[BidResult, str]] | None = None,
    references: dict[str, str] | None = None,
) -> str:
    decided = decided or {}
    unconfirmed = "- 주의: 자격 미확정 상태(담당자 미응답)입니다. 의견은 참고용입니다." if eligibility.unconfirmed else ""
    return TASK_DESCRIPTION.safe_substitute(
        **notice_values(request), eligibility=_eligibility(eligibility), unconfirmed=unconfirmed,
        requirements=_requirements(requirements),
        criteria="\n".join(_criterion_line(c, decided.get(c.name)) for c in knowledge.criteria),
        rules="\n".join(f"{i}. {r}" for i, r in enumerate(knowledge.fitness_rules, 1)),
        cases=_cases(cases), aggregates=_aggregates(history, competition), similar=_similar(similar or [], references),
        human_notes=human_notes_text(human_notes),
    )


def build_crew(
    *, request: AnalyzeRequest, requirements: RfpSummary, eligibility: Eligibility, knowledge: Knowledge,
    cases: list[ProjectCase], history: History, competition: Competition, human_notes: list[str],
    decided: dict[str, RuleJudgement] | None = None, similar: list[tuple[BidResult, str]] | None = None,
    references: dict[str, str] | None = None,
) -> Crew:
    agent = Agent(
        role=ROLE, goal=GOAL, backstory=BACKSTORY,
        tools=[],
        llm=build_llm("fitness"), allow_delegation=False, max_iter=3, verbose=False,
    )
    task = Task(
        description=task_description(request=request, requirements=requirements, eligibility=eligibility,
                                     knowledge=knowledge, cases=cases, history=history, competition=competition,
                                     human_notes=human_notes, decided=decided, similar=similar,
                                     references=references),
        expected_output="FitnessDraft 스키마를 따르는 JSON",
        agent=agent,
        output_pydantic=FitnessDraft,
    )
    return Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)


# ---------------------------------------------------------------- 프롬프트 원문

BACKSTORY = """\
당신은 LG CNS 공공사업의 참여 적합도 검토자입니다. 자격이 되는 공고가 LG CNS가 응찰할 만한 사업인지, 기준표 적합도 기준마다 충족/미충족을 판정하고 과거 사례로 근거를 냅니다. '높음/보통/낮음' 등급은 판정 결과로 코드가 점수를 계산해 정합니다. 공고를 거르지 않고 의견과 근거만 내며, 최종 결정은 사람이 합니다."""

TASK_DESCRIPTION = Template("""\
# 대상 공고
- 공고명: $name ($org)
- 사업금액: $amount
- 자격 확인 결과: $eligibility
$unconfirmed

# 제안요청서 분석 결과
$requirements

# 적합도 기준 (기준표_2026 · LG 응찰 사업 vs 응찰 안 한 사업 비교)
$criteria

# Agent가 지킬 것
$rules

# 사업 사례 (기출 해설 · 자격이 됐던 사업과 LG 결과)
$cases

# 유사 공고 집계 (코드가 개찰결과에서 계산한 값)
$aggregates

# 유사 공고 (유사 공고 매칭 Agent가 개찰결과에서 고른 목록)
$similar

$human_notes

# 할 일
1. criteria: '코드 판정 완료'가 아닌 기준만 result(MET 충족 / NOT_MET 미충족)와 basis(근거 한 줄)를 냅니다. '코드 판정 완료' 기준은 공고 정보로 이미 정해졌으니 넣지 않습니다(넣어도 무시됩니다). 기준마다 적힌 '충족 정의'를 그대로 따릅니다(종합 점수 계산에 쓰입니다). '확인 필요'는 없습니다. 문서에서 답을 못 찾아도 공고명·수요기관·세부품명으로 MET/NOT_MET 중 하나를 고릅니다. 문서 근거가 있으면 evidence(source, file_id, page, quote 원문 그대로)를 넣습니다.
2. opinion_summary: 코드 판정을 포함한 기준 충족 사실과 사례를 바탕으로 한 한 줄 근거 요약. 높음/보통/낮음 같은 등급 표현은 쓰지 않습니다(코드가 점수로 정함). 기준 하나만으로 결론 내지 않습니다(사례가 적음).
3. similar_cases: 위 '유사 공고' 목록에 있는 공고만 최대 3개를 공고번호(bid_no)로 인용하고 why_similar를 씁니다(목록의 이유를 써도 됩니다). 목록에 없는 공고번호는 쓰지 않습니다. 사업 사례는 판단 참고용이며 similar_cases에 넣지 않습니다. 사례 결과와 다른 판단을 하면 why_not_followed에 이유를 씁니다. 사례 결과를 그대로 따라 하지 않습니다.
4. questions: 인력 여유·수익성·경쟁사·전략처럼 공고에 없는 정보를 담당자 확인 질문으로 만듭니다. source_item에는 관련 기준(C1~C5) 또는 요구사항 항목(scope, staffing, track_record, evaluation, cautions)을 씁니다.""")
