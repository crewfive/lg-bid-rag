"""적합도 검토 Agent."""

from __future__ import annotations

from string import Template


from agent.agents.base import human_notes_text, notice_values, won
from agent.flow.aggregate import US
from agent.flow.criteria_rules import RuleJudgement
from agent.flow.score import CRITERION_RULES, met_rule
from agent.knowledge.models import FitnessCriterion, Knowledge, ProjectCase
from agent.sources.bid_results import BidResult
from contracts.schemas import AnalyzeRequest, Competition, Eligibility, Fitness, History, RfpSummary


# ============================================================================
# 프롬프트 원문: Role → Goal → Backstory → Task (CrewAI Agent·Task와 같은 네 칸)
# 문구를 바꾸면 판정 결과가 달라질 수 있어, 고치면 측정을 다시 한다
# ============================================================================

# Role: 이 Agent는 누구인가
ROLE = "참여 적합도 검토자"

# Goal: 끝내야 할 결과
GOAL = "기준표_2026 적합도 기준마다 충족/미충족을 판정하고 유사 사례로 근거를 낸다. 등급은 코드가 점수로 정한다. 공고를 거르지 않는다"

# Backstory: 판단 기준과 하지 않는 일
BACKSTORY = """\
당신은 LG CNS 공공사업의 참여 적합도 검토자입니다. 자격이 되는 공고가 LG CNS가 응찰할 만한 사업인지, 기준표 적합도 기준마다 충족/미충족을 판정하고 과거 사례로 근거를 냅니다. '높음/보통/낮음' 등급은 판정 결과로 코드가 점수를 계산해 정합니다. 공고를 거르지 않고 의견과 근거만 내며, 최종 결정은 사람이 합니다."""

# Task 1 (기준별 판정): 출력 형식은 output.py의 FitnessDraft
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
3. similar_cases: 위 '유사 공고' 목록에 있는 공고만 최대 3개를 공고번호(bid_no)로 인용합니다. 목록에 없는 공고번호는 쓰지 않습니다. 사업 사례는 판단 참고용이며 similar_cases에 넣지 않습니다.\n   - why_similar: 이번 공고와 무엇이 같고(과업·대상 시스템·발주기관 유형) 무엇이 다른지(규모·범위·시기)를 구체적으로 한 문장. '공공 서비스 개선을 목표로 한다'처럼 어느 사업에나 맞는 말은 쓰지 않습니다.\n   - why_not_followed: 이 사례가 이번 응찰 판단에 주는 시사점 한 문장. 사례 결과에 따라 관점이 다릅니다: LG CNS(엘지씨엔에스, 우리 회사)가 낙찰·응찰했으면 이번 공고에 쓸 수 있는 실적·경험인지, 다른 회사가 낙찰했으면 그 회사가 이번 공고의 예상 경쟁사라는 점과 무엇을 확인할지, 유찰·취소면 수요나 조건에서 확인할 점. 반드시 위 목록에 적힌 그 사례의 실제 결과(낙찰사 이름 또는 유찰·취소, 응찰 업체 수, LG CNS 응찰 여부)를 근거로 씁니다. 사례마다 결과가 다르므로 문장도 달라야 하며, 같은 문장을 반복하지 않습니다. 목록과 다른 사실(유찰인데 '낙찰', 응찰 수가 다름 등)은 쓰지 않습니다. 결과만 되풀이하거나('LG는 응찰하지 않았다'), LG가 왜 응찰하지 않았는지처럼 기록에 없는 사정을 추측하지 않습니다.
4. questions: 인력 여유·수익성·경쟁사·전략처럼 공고에 없는 정보를 담당자 확인 질문으로 만듭니다. source_item에는 관련 기준(C1~C5) 또는 요구사항 항목(scope, staffing, track_record, evaluation, cautions)을 씁니다.""")

# Task 2 (점수가 정해진 뒤 해석 2문장): 출력 형식은 output.py의 FitnessSummaryDraft
SUMMARY_TASK = Template("""\
# 대상 공고
- 공고명: $name ($org)
- 사업금액: $amount
$unconfirmed

# 코드가 정한 적합도 (바꾸지 않습니다)
- 등급: $grade
- 점수 근거: $score_text
  (A 적합도 기준은 충족하면 배점 전부·미충족 0점, AI·지능형 분야는 참고 표시만이라 0점. B 과거 이력은 유사 공고·동일 기관에서 LG가 응찰한 비율. 표본이 3건 미만인 항목은 '데이터 없음'으로 빠지고 남은 배점으로 100점 환산)

# 기준별로 얻은 점수와 그 사실 (코드 판정)
$criteria

# 과거 이력·경쟁 (개찰결과에서 코드가 센 값)
$aggregates

# 유사 공고
$similar

# 제안요청서 분석 결과
$requirements

# 할 일
summary: 위 '점수 근거'는 화면에 그대로 먼저 보입니다. 그 뒤에 붙일 해석 2문장만 씁니다.
1. 과거 유사 사업·경쟁 상황이 이번 공고에 주는 의미 한 문장(LG CNS가 낙찰한 유사 실적이 있는지, 어느 회사가 주로 낙찰했는지 등 위 자료에 있는 사실로). 비교할 자료가 없으면 '비교할 과거 유사 사업이 부족하다'고 씁니다.
2. 담당자가 먼저 확인할 것 한 가지(제안요청서 분석 결과와 위 자료에서 고릅니다).
지킬 것: 점수·기준 판정을 다시 설명하지 않습니다(점수 근거에 이미 있음). 위 등급과 반대로 읽히는 결론을 쓰지 않습니다. 위에 없는 숫자나 사실을 만들지 않습니다. LG CNS(엘지씨엔에스)는 우리 회사입니다.""")


# ============================================================================
# Task의 $이름 칸을 채우는 함수 (프롬프트 문구 아님)
# ============================================================================


def task_description(
    *, request: AnalyzeRequest, requirements: RfpSummary, eligibility: Eligibility, knowledge: Knowledge,
    cases: list[ProjectCase], history: History, competition: Competition, human_notes: list[str],
    decided: dict[str, RuleJudgement] | None = None, similar: list[tuple[BidResult, str]] | None = None,
    references: dict[str, str] | None = None, summaries: dict[str, str] | None = None,
) -> str:
    decided = decided or {}
    unconfirmed = "- 주의: 자격 미확정 상태(담당자 미응답)입니다. 의견은 참고용입니다." if eligibility.unconfirmed else ""
    return TASK_DESCRIPTION.safe_substitute(
        **notice_values(request), eligibility=_eligibility(eligibility), unconfirmed=unconfirmed,
        requirements=_requirements(requirements),
        criteria="\n".join(_criterion_line(c, decided.get(c.name)) for c in knowledge.criteria),
        rules="\n".join(f"{i}. {r}" for i, r in enumerate(knowledge.fitness_rules, 1)),
        cases=_cases(cases), aggregates=_aggregates(history, competition), similar=_similar(similar or [], references, summaries),
        human_notes=human_notes_text(human_notes),
    )


def summary_description(*, request: AnalyzeRequest, requirements: RfpSummary, eligibility: Eligibility,
                        fitness: Fitness, grade: str) -> str:
    """점수·등급이 정해진 뒤 담당자에게 보일 해석. fitness.opinion_summary에는 코드가 쓴 점수 근거가 들어 있다."""
    def line(c):  # 기준 이름이 역방향('SW가 아닌 용역', '계획수립 사업이 아니면 충족')이라 충족/미충족을 주면 거꾸로 읽는다
        rule = CRITERION_RULES.get(c.criterion)  # → 얻은 점수와 사실만 준다
        full = rule.max if rule else 0
        got = full if c.result.value == "MET" else 0
        head = "배점 없음(참고 표시)" if not full else (f"+{got:g}점 얻음" if got else f"0/{full:g}점")
        return f"- {head} ← 사실: {c.basis} (이 기준의 정의: {met_rule(c.criterion) or '-'})"
    criteria = "\n".join(line(c) for c in fitness.criteria)
    similar = "\n".join(f"- {s.bid_no} {s.name} | 결과: {s.result} | 유사 이유: {s.why_similar}"
                         for s in fitness.similar_cases) or "- 없음"
    return SUMMARY_TASK.safe_substitute(
        **notice_values(request), grade=grade, score_text=fitness.opinion_summary, criteria=criteria,
        aggregates=_aggregates(fitness.history, fitness.competition), similar=similar,
        requirements=_requirements(requirements),
        unconfirmed="- 주의: 자격 미확정 상태입니다. 해석에 '자격 확인이 먼저'라는 점을 넣습니다." if eligibility.unconfirmed else "",
    )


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


def _lg_line(r: BidResult) -> str:
    """개찰결과에서 바로 읽히는 사실만: 응찰 업체 수, LG 참여, 금액."""
    if not r.bidders:
        lg = "응찰 명단 없음"
    else:
        lg = f"응찰 {len(r.bidders)}개사, LG CNS {'응찰' if any(b.name == US for b in r.bidders) else '미응찰'}"
    return lg + (f", 금액 {won(r.amount)}" if r.amount else "")


def _similar(similar: list[tuple[BidResult, str]], references: dict[str, str] | None = None,
             summaries: dict[str, str] | None = None) -> str:
    """references: R2 선정 공고의 검수된 분야 참고, summaries: R2 과업 요약(공고번호별). 있을 때만 붙인다."""
    references, summaries = references or {}, summaries or {}
    return "\n".join(
        f"- {r.bid_no} | {r.name} | {r.org} | {r.outcome}{f' (낙찰: {r.winner})' if r.winner else ''} | {_lg_line(r)}"
        f" | 고른 이유: {why}"
        + (f" | 과업 요약: {summaries[r.bid_no]}" if r.bid_no in summaries else "")
        + (f" | 과거 분야 분류(참고값, 현재 공고 판단 아님): {references[r.bid_no]}" if r.bid_no in references else "")
        for r, why in similar
    ) or "- 없음 → similar_cases는 빈 배열"


def _criterion_line(c: FitnessCriterion, decided: RuleJudgement | None) -> str:
    s = f"- {c.criterion_id} {c.name}: LG 응찰 사업 중 {c.bid_ratio}, 응찰 안 한 사업 중 {c.no_bid_ratio}. 쓰는 법: {c.how_to_use}"
    if decided:  # 코드가 공고 정보로 판정한 기준은 LLM이 다시 판정하지 않는다
        return s + f" / 코드 판정 완료 {decided.result.value}: {decided.basis} → criteria에 넣지 않음"
    return s + (f" / 충족 정의: {rule}" if (rule := met_rule(c.name)) else "")
