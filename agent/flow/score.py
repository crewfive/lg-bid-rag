"""종합 점수 (A 적합도 80 + B 과거 이력 20)와 적합도 등급.

LLM은 숫자를 내지 않는다. A는 적합도 검토 Agent의 기준별 판정(충족/미충족), B는 aggregate.py의 집계값으로 계산한다.
C(경쟁 강도 10점)는 2026-12-03 팀 합의로 뺐다(개찰결과가 적어 거의 늘 '데이터 없음'). 경쟁 정보는 Fitness.competition 사실로만 보인다.
응답(fit_summary.score)에는 최종 점수만 넣고, 섹션·항목별 집계는 로그로만 남긴다 (2026-10-11 회의 결정).
배점·등급 근거: 기준표 사업 사례 18건 중 테스트 공고 3건을 뺀 15건(LG 응찰 10, 응찰 안 함 5)에서
"이 특징이 있으면 LG가 응찰할 확률이 올라가는가"로 정했다. 사례가 적어 참고값이며, 값은 이 파일 상단 상수만 고치면 된다.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, Field

from contracts.schemas import CriterionResult, CriterionResultItem, FitnessOpinion, History


class ScoreItem(BaseModel):
    key: str
    label: str
    value: str | None = None
    result: CriterionResult | None = None  # A 적합도 항목만
    max: float
    score: float | None = None  # no_data면 None
    basis: str | None = None
    no_data: bool = False


class ScoreSection(BaseModel):
    label: str
    max: float
    score: float | None = None  # 모든 항목이 no_data면 None
    sample_size: int | None = None
    no_data: bool = False
    items: list[ScoreItem] = Field(default_factory=list)


class Score(BaseModel):
    total: float | None = None  # 100점 환산 (no_data 항목의 배점은 빼고 환산)
    max: int = 100
    provisional: bool = False  # 자격 미확정이면 잠정
    excluded_max: float = 0  # 데이터 없음으로 빠진 배점 합
    fitness: ScoreSection
    history: ScoreSection


@dataclass(frozen=True)
class CriterionRule:
    max: float
    met_rule: str  # 적합도 검토 Agent 프롬프트에 그대로 들어가는 '충족' 정의


# A. 적합도 80점(12-03 A:B = 8:2 합의, 기존 70점 비율 그대로 늘림) — 기준표_2026 '적합도 기준' 시트의 기준 이름으로 찾는다 (시트 순서가 바뀌어도 안전)
# 판정은 충족(배점 전부)/미충족(0점) 둘뿐이다. 네 기준 모두 사업명·수요기관·금액·세부품명만으로 정할 수 있다.
# 응찰 확률(15건): 해당 사업 vs 아닌 사업. 일부 기준은 사례가 2~3건뿐이라 차이를 두지 않고 같은 점수로 둔다.
CRITERION_RULES: dict[str, CriterionRule] = {
    # 3/3 (100%) vs 7/12 (58%)
    "사법·수사 분야": CriterionRule(20, "사업명·수요기관이 사법·수사 분야(법원·검찰·경찰·법무 등)면 충족"),
    # 7/9 (78%) vs 3/6 (50%)
    "사업금액 20억 이상": CriterionRule(20, "공고 사업금액(추정가격+부가세)이 20억 이상이면 충족"),
    # 3/3 (100%) vs 7/12 (58%)
    "SW가 아닌 용역": CriterionRule(20, "세부품명·사업명이 SW가 아닌 용역(연구·결제대행·지원 등)이면 충족"),
    # 6/9 (67%) vs 4/6 (67%) — 응찰 확률이 같아 점수를 줄 근거가 없다. 판정은 참고 표시만
    "AI·지능형 분야": CriterionRule(0, "사업명·세부품명이 AI·지능형 분야면 충족 (참고 표시만, 점수 없음)"),
    # 해당 13건 중 10건 (77%) vs 10억 미만 계획수립 2건 중 0건 (0%)
    "ISP·ISMP 계획수립": CriterionRule(
        20, "ISP·ISMP 계획수립 사업이 아니거나, 계획수립 사업이어도 사업금액 10억 이상이면 충족. 10억 미만 계획수립 사업이면 미충족"
    ),
}

# B. 과거 이력 20점 (임시 배점, 과거 데이터를 더 모으면 보충)
SAME_ORG_MAX = 10  # 동일 수요기관: LG 응찰 이력 있음 10 / 없음 0
SIMILAR_MAX = 10  # 유사 사업: LG 응찰 비율 × 10

# 등급 (15건을 점수로 나눠 각 묶음의 LG 응찰 수): 75점 이상 높음 4/4, 50~75 보통 5/7, 50 미만 낮음 1/4
GRADE_HIGH_MIN = 75.0
GRADE_MEDIUM_MIN = 50.0

MIN_SAMPLES = 3  # 표본이 이보다 적은 지표는 '데이터 없음' → 배점에서 빼고 100점으로 환산


def met_rule(criterion_name: str) -> str | None:
    rule = CRITERION_RULES.get(criterion_name)
    return rule.met_rule if rule else None


def _section(label: str, items: list[ScoreItem], sample_size: int | None = None) -> ScoreSection:
    scored = [i for i in items if not i.no_data]
    return ScoreSection(
        label=label,
        max=sum(i.max for i in items),
        score=round(sum(i.score for i in scored), 1) if scored else None,
        sample_size=sample_size,
        no_data=not scored,
        items=items,
    )


def _fitness_section(criteria: list[CriterionResultItem]) -> ScoreSection:
    by_name = {c.criterion: c for c in criteria}
    items = []
    for name, rule in CRITERION_RULES.items():
        c = by_name.get(name)
        met = c is not None and c.result is CriterionResult.MET  # 충족이 아니면(빠뜨린 기준 포함) 미충족
        items.append(ScoreItem(
            key=c.criterion_id if c else name, label=name,
            result=CriterionResult.MET if met else CriterionResult.NOT_MET, max=rule.max,
            score=rule.max if met else 0.0, basis=c.basis if c else "Agent 판정 누락 → 미충족",
        ))
    return _section("A. 적합도", items)


def _history_section(h: History) -> ScoreSection:
    org = h.same_org
    if org is None or org.notice_count < MIN_SAMPLES:
        same_org = ScoreItem(key="same_org", label="동일 수요기관 응찰 이력", max=SAME_ORG_MAX, no_data=True,
                             basis=f"동일 기관 과거 사업 {org.notice_count if org else 0}건 (기준 {MIN_SAMPLES}건 미만)")
    else:
        pts = SAME_ORG_MAX if org.bid_count else 0
        same_org = ScoreItem(key="same_org", label="동일 수요기관 응찰 이력",
                             value=f"참여 {org.bid_count}건, 낙찰 {org.win_count}건", max=SAME_ORG_MAX, score=pts,
                             basis=f"동일 기관 과거 사업 {org.notice_count}건 (재공고는 1건)")
    sim = h.similar_projects
    if sim is None or sim.notice_count < MIN_SAMPLES:
        similar = ScoreItem(key="similar_projects", label="유사 사업 응찰 이력", max=SIMILAR_MAX, no_data=True,
                            basis=f"유사 공고 {sim.notice_count if sim else 0}건 (기준 {MIN_SAMPLES}건 미만)")
    else:
        similar = ScoreItem(key="similar_projects", label="유사 사업 응찰 이력",
                            value=f"{sim.label} · 참여 {sim.bid_count}건, 낙찰 {sim.win_count}건", max=SIMILAR_MAX,
                            score=round(SIMILAR_MAX * sim.bid_count / sim.notice_count, 1),
                            basis=f"유사 공고 {sim.notice_count}건 중 LG 응찰 {sim.bid_count}건 (매칭은 Agent)")
    return _section("B. 과거 이력", [same_org, similar], sample_size=h.sample_size)


def compute_score(
    criteria: list[CriterionResultItem], history: History, *, provisional: bool
) -> Score:
    sections = [_fitness_section(criteria), _history_section(history)]
    items = [i for s in sections for i in s.items if not i.no_data]
    available = sum(i.max for i in items)
    total = round(sum(i.score for i in items) / available * 100, 1) if available else None
    return Score(
        total=total, provisional=provisional, excluded_max=sum(s.max for s in sections) - available,
        fitness=sections[0], history=sections[1],
    )


def grade(total: float | None) -> FitnessOpinion:
    """종합 점수 → 적합도 등급. 점수를 낼 데이터가 없으면 보통(→ ai_opinion HOLD)."""
    if total is None:
        return FitnessOpinion.MEDIUM
    if total >= GRADE_HIGH_MIN:
        return FitnessOpinion.HIGH
    return FitnessOpinion.MEDIUM if total >= GRADE_MEDIUM_MIN else FitnessOpinion.LOW


def score_log_lines(score: Score) -> list[str]:
    """로그용: 종합 → 섹션 → 항목 순으로 한 줄씩."""
    def num(v):
        return "데이터 없음" if v is None else f"{v:g}"

    lines = [f"종합 {num(score.total)}/{score.max}"
             f"{' (잠정)' if score.provisional else ''}, 데이터 없음으로 뺀 배점 {score.excluded_max:g}"]
    for sec in (score.fitness, score.history):
        lines.append(f"  {sec.label} {num(sec.score)}/{sec.max:g}"
                     + (f" (표본 {sec.sample_size}건)" if sec.sample_size is not None else ""))
        for i in sec.items:
            tag = i.result.value if i.result else (i.value or "-")
            lines.append(f"    - {i.key} {i.label}: {num(i.score)}/{i.max:g} [{tag}] {i.basis or ''}".rstrip())
    return lines
