"""Agent 출력(Draft) → 인터페이스 v1 출력 모델, ai_opinion 매핑 (설계 D4, 3-1 ⑫)."""

from __future__ import annotations

import re

from agent.agents.fitness.output import FitnessDraft
from agent.agents.requirements.output import REQUIREMENT_FIELDS, DraftText, RequirementsDraft
from agent.flow.aggregate import US
from agent.flow.criteria_rules import RuleJudgement
from agent.flow.guards import evidence_label, to_evidence
from agent.flow.score import Score, compute_score, grade
from agent.knowledge.models import FitnessCriterion, ProjectCase
from contracts.schemas import (
    AiOpinion,
    AttachmentKind,
    Budget,
    Competition,
    CriterionResult,
    CriterionResultItem,
    Evidence,
    EvidenceSource,
    FactItem,
    FitSummary,
    Fitness,
    FitnessOpinion,
    History,
    Notice,
    NoticeInfo,
    Overall,
    Question,
    RfpSummary,
    SimilarCase,
    TextItem,
)
from agent.sources.bid_results import BidResult
from agent.sources.documents import ParsedDocument

NOT_STATED = "기재 없음"
FIELD_LABELS = {
    "scope": "② 사업 범위", "period": "② 사업 기간", "budget": "② 사업 금액", "staffing": "② 요구 인력",
    "track_record": "② 요구 실적", "evaluation": "② 평가 기준", "cautions": "② 주의 조항",
}
OPINION_LABEL = {FitnessOpinion.HIGH: "높음", FitnessOpinion.MEDIUM: "보통", FitnessOpinion.LOW: "낮음"}


def build_notice_info(notice: Notice, rfp_summary: RfpSummary | None) -> NoticeInfo:
    """응답의 공고 기본 정보. 사업기간은 나라장터 API에 칸이 없어 서버 입력이 비어 있으므로,
    제안요청서 분석에서 문서로 뽑은 사업기간이 있으면 그것으로 채운다."""
    info = NoticeInfo.from_notice(notice)
    period = rfp_summary.period.text if rfp_summary else None
    if info.period is None and period and period != NOT_STATED:
        info = info.model_copy(update={"period": period})
    return info


def map_ai_opinion(overall: Overall, fitness: FitnessOpinion | None, unconfirmed: bool) -> AiOpinion:
    """적합도까지 끝난 공고는 이분법: 높음·보통 → 정밀 검토 권장, 낮음 → 제외 권장 (2026-10-17).
    보류는 자격이 확정되지 않아 사람이 봐야 하는 경우에만 쓴다.

    보통을 검토 쪽에 둔 이유: 기준표_2026 사업 사례에서 보통(50점) 구간 8건 중 6건이 LG 낙찰 사업
    (예보시스템, 장학재단 ISMP, KAC 마스터플랜 등). 낮음(50점 미만) 4건 중 LG 응찰은 1건(탈락).
    """
    if overall is Overall.INELIGIBLE:
        return AiOpinion.RECOMMEND_EXCLUDE
    if overall is not Overall.ELIGIBLE or fitness is None:
        return AiOpinion.HOLD
    if fitness is FitnessOpinion.LOW:
        return AiOpinion.RECOMMEND_EXCLUDE
    if unconfirmed:  # G9: 자격이 문서로 확정되지 않았으면(담당자가 계속 진행) 검토 권장 대신 보류
        return AiOpinion.HOLD
    return AiOpinion.RECOMMEND_REVIEW


def _text_item(d: DraftText, docs: list[ParsedDocument]) -> TextItem:
    text = (d.text or "").strip()
    if not text or text == NOT_STATED:
        return TextItem(text=NOT_STATED, evidence=None)
    return TextItem(text=text, evidence=to_evidence(d.evidence, docs))


def api_budget(notice: Notice) -> Budget | None:
    """나라장터 API 금액이 있으면 그 값으로 사업금액을 정한다. LLM이 문서에서 옮겨 적은 금액보다 우선.

    공고서의 '사업금액'은 추정가격 + 부가세와 같다. 부가세가 없으면 추정가격을 부가세 제외로 쓴다.
    """
    if notice.amount is None:
        return None
    if notice.vat is not None:
        amount, vat_included, label = notice.amount + notice.vat, True, "나라장터 공고 정보 (추정가격 + 부가세)"
    else:
        amount, vat_included, label = notice.amount, False, "나라장터 공고 정보 (추정가격)"
    return Budget(amount=amount, vat_included=vat_included,
                  evidence=Evidence(source=EvidenceSource.HEADER, quote=f"{amount:,}원", label=label))


# '사업기간: …', '납 품 기 한 : …' 처럼 글자 사이 공백이 있어도 잡는다
_PERIOD = re.compile(r"(?:사\s*업|계\s*약|용\s*역|연\s*구|수\s*행|납\s*품)\s*기\s*[간한]\s*[:：]\s*(\S[^\n]*)")


def doc_period(docs: list[ParsedDocument]) -> TextItem | None:
    """제안요청서·공고서의 기간 줄을 그대로 쓴다. LLM이 문서에 있는 기간을 놓치거나 바꿔 적는 것을 막는다."""
    for kind, source in ((AttachmentKind.RFP, EvidenceSource.RFP), (AttachmentKind.NOTICE_DOC, EvidenceSource.NOTICE_DOC)):
        for doc in docs:
            if not doc.ok or doc.kind is not kind:
                continue
            for p in doc.pages:
                if m := _PERIOD.search(p.text):
                    return TextItem(text=m.group(1).strip(), evidence=Evidence(
                        source=source, file_id=doc.file_id, page=p.page, quote=m.group(0).strip(),
                        label=evidence_label(source, p.page, doc)))
    return None


def build_rfp_summary(draft: RequirementsDraft, docs: list[ParsedDocument], notice: Notice) -> RfpSummary:
    return RfpSummary(
        scope=_text_item(draft.scope, docs),
        period=doc_period(docs) or _text_item(draft.period, docs),
        budget=api_budget(notice) or Budget(
            amount=draft.budget.amount,
            vat_included=draft.budget.vat_included,
            evidence=to_evidence(draft.budget.evidence, docs),
        ),
        staffing=_text_item(draft.staffing, docs),
        track_record=_text_item(draft.track_record, docs),
        evaluation=_text_item(draft.evaluation, docs),
        cautions=_text_item(draft.cautions, docs),
        domains=list(dict.fromkeys(t.domain for t in draft.domains)),
    )


def unverified_requirement_fields(summary: RfpSummary) -> list[str]:
    out = []
    for f in REQUIREMENT_FIELDS:
        ev = getattr(summary, f).evidence
        if ev is not None and not ev.verified:
            out.append(f)
    return out


def _case_result(r: BidResult) -> str:
    if r.winner == US:
        return "LG CNS 낙찰"
    if any(b.name == US for b in r.bidders):
        return f"LG CNS 참여, {r.winner or r.outcome} 낙찰" if r.winner else "LG CNS 참여"
    return f"{r.winner} 낙찰 (LG CNS 미참여)" if r.winner else r.outcome


def build_fitness(
    draft: FitnessDraft,
    criteria: list[FitnessCriterion],
    history: History,
    competition: Competition,
    results: list[BidResult],
    docs: list[ParsedDocument],
    rules: dict[str, RuleJudgement],
    allowed: set[str] | None = None,
) -> tuple[Fitness, list[Question]]:
    """allowed: 유사 공고 매칭 Agent가 고른 공고번호. 있으면 그 밖의 인용은 버린다 (유사 사례 고르기는 매칭 Agent 몫)."""
    drafts = {d.criterion_id: d for d in draft.criteria}
    items = []
    for c in criteria:  # 코드 판정이 있으면 그것을, 없으면 LLM 판정을 쓴다
        rule, d = rules.get(c.name), drafts.get(c.criterion_id)
        if rule is None and d is None:
            continue  # 점수 계산에서 미충족으로 본다
        items.append(CriterionResultItem(
            criterion_id=c.criterion_id, criterion=c.name,
            result=rule.result if rule else d.result, basis=rule.basis if rule else d.basis,
            evidence=None if rule else to_evidence(d.evidence, docs), few_samples=c.few_samples,
        ))
    by_no = {r.bid_no: r for r in results}
    cases = [
        SimilarCase(
            bid_no=c.bid_no, name=by_no[c.bid_no].name, result=_case_result(by_no[c.bid_no]),
            why_similar=c.why_similar, why_not_followed=c.why_not_followed,
        )
        for c in draft.similar_cases
        if c.bid_no in by_no and (allowed is None or c.bid_no in allowed)  # 개찰결과·매칭 목록에 없는 공고번호는 버림
    ]
    labels = {c.criterion_id: f"{c.criterion_id} {c.name}" for c in criteria} | FIELD_LABELS
    questions = [
        Question(question_id=f"q{i}", question=q.question, source_item=q.source_item,
                 source_label=labels.get(q.source_item))
        for i, q in enumerate(draft.questions, start=1)
    ]
    score = compute_score(items, history, provisional=False)  # 등급은 잠정 여부와 무관
    fitness = Fitness(
        opinion=grade(score.total), opinion_summary=score_summary(score), criteria=items,
        history=history, competition=competition, similar_cases=cases,
    )
    return fitness, questions


def score_summary(score: Score) -> str:
    """등급을 정한 점수 근거를 코드로 쓴다. LLM 요약은 배점·과거 이력을 몰라 등급과 반대로 읽힐 수 있어 쓰지 않는다(12-03)."""
    def items(result):
        return ", ".join(f"{i.label}({i.score:g})" for i in score.fitness.items if i.result is result) or "없음"
    parts = [f"{score.total:g}점" if score.total is not None else "점수 데이터 없음",
             f"충족 {items(CriterionResult.MET)}", f"미충족 {items(CriterionResult.NOT_MET)}"]
    hist = [i.basis.split(" (")[0] + ("" if i.key == "similar_projects" else f" 중 {i.value}")
            for i in score.history.items if not i.no_data]  # 예: 유사 공고 3건 중 LG 응찰 1건
    if hist:
        parts.append(f"과거 이력 {score.history.score:g}/{score.history.max:g}점({', '.join(hist)})")
    return " · ".join(parts)


# 기준 이름이 역방향이라('SW가 아닌 용역', '계획수립 사업이 아니면 충족') 충족·미충족을 사실 문장으로 바꿔 쓴다
_FACT = {
    "사법·수사 분야": ("사법·수사 분야", "사법·수사 분야 아님"),
    "사업금액 20억 이상": ("사업금액 20억 이상", "사업금액 20억 미만"),
    "SW가 아닌 용역": ("SW가 아닌 용역", "SW 개발·운영 사업"),
    "ISP·ISMP 계획수립": ("소규모 계획수립 감점 없음", "10억 미만 계획수립 사업"),
}


def score_reason(score: Score) -> str:
    """등급이 나온 이유를 사실로(코드). LLM은 역방향 기준을 자주 거꾸로 읽어 이 부분은 맡기지 않는다."""
    got = [i for i in score.fitness.items if i.max and i.result is CriterionResult.MET]
    lost = [i for i in score.fitness.items if i.max and i.result is not CriterionResult.MET]
    def part(label, items, k):
        return f"{label} {sum(i.max for i in items):g}점({', '.join(_FACT.get(i.label, (i.label, i.label))[k] for i in items)})"
    pieces = [part("얻은 점수", got, 0)] if got else []
    pieces += [part("못 받은 점수", lost, 1)] if lost else []
    h = score.history
    hist = "과거 이력은 비교할 개찰결과가 부족해 점수에서 빠짐" if h.no_data else f"과거 이력 {h.score:g}/{h.max:g}점"
    head = f"{score.total:g}점" if score.total is not None else "점수 없음"
    return f"{head}. 적합도 기준 {', '.join(pieces) or '판정 없음'}. {hist}."


def fitness_reason_summary(fitness: Fitness, unconfirmed: bool) -> str:
    s = f"적합도 {OPINION_LABEL[fitness.opinion]}: {fitness.opinion_summary}"
    return f"[자격 미확정 · 판단 보류] {s}" if unconfirmed else s


def _criterion_facts(fitness: Fitness, criteria: list[FitnessCriterion]) -> list[FactItem]:
    by_id = {c.criterion_id: c for c in fitness.criteria}
    out = []
    for k in criteria:
        c = by_id.get(k.criterion_id)
        out.append(FactItem(
            key=k.criterion_id, label=k.name,
            fact=c.basis if c else "적합도 검토 Agent 판정 없음",
            reference=f"기준표_2026: LG 응찰 사업 중 {k.bid_ratio}, 응찰 안 한 사업 중 {k.no_bid_ratio}",
            result=c.result if c else CriterionResult.NOT_MET,
            evidence=c.evidence if c else None, few_samples=k.few_samples,
        ))
    return out


def _history_facts(h: History) -> list[FactItem]:
    org, sim = h.same_org, h.similar_projects
    return [
        FactItem(key="same_org", label="동일 수요기관 이력",
                 fact=(f"과거 공고 {org.notice_count}건 중 LG CNS 응찰 {org.bid_count}건, 낙찰 {org.win_count}건"
                       if org else "개찰결과에 같은 수요기관의 과거 공고 없음"),
                 reference=h.basis),
        FactItem(key="similar_projects", label="유사 사업 이력",
                 fact=(f"유사 공고 {sim.notice_count}건({sim.label}) 중 LG CNS 응찰 {sim.bid_count}건, 낙찰 {sim.win_count}건"
                       if sim and sim.notice_count else "유사 공고 없음"),
                 reference="유사 공고 선정은 유사 공고 매칭 Agent, 건수는 개찰결과에서 계산"),
    ]


def _competition_facts(c: Competition) -> list[FactItem]:
    inc = c.incumbent
    items = [
        FactItem(key="avg_bidders", label="평균 응찰 업체 수",
                 fact=f"응찰 명단이 있는 유사 공고 {c.sample_size}건 평균 {c.avg_bidders}곳"
                 if c.avg_bidders is not None else "응찰 명단이 있는 유사 공고 없음",
                 reference=c.basis),
        FactItem(key="incumbent", label="직전 사업 낙찰자",
                 fact=f"{inc.name}{' (LG CNS)' if inc.is_us else ''}" if inc else "직전 사업을 찾지 못함",
                 reference=f"직전 사업 공고번호 {inc.prev_bid_no}" if inc and inc.prev_bid_no else None),
    ]
    if c.top_competitors:
        items.append(FactItem(key="top_competitors", label="유사 공고 응찰 상위 업체",
                              fact=", ".join(c.top_competitors), reference=c.basis))
    return items


def build_fit_summary(
    fitness: Fitness, criteria: list[FitnessCriterion], project_cases: list[ProjectCase], *, min_samples: int
) -> FitSummary:
    """프론트용 사실 요약. 점수·평가어 없이 공고 사실과 기준표_2026 대조값만 담는다."""
    lost = sum(p.lg_result == "참여했지만 떨어짐" for p in project_cases)
    limits = [f"기준표_2026 사업 사례 {len(project_cases)}건(LG 탈락 {lost}건)에서 센 비율이라 참고값입니다"]
    few = [c.name for c in criteria if c.few_samples]
    if few:
        limits.append(f"기준표에 '사례 적음'으로 표시된 기준: {', '.join(few)}")
    org = fitness.history.same_org
    small = [label for label, n in (
        ("동일 수요기관 이력", org.notice_count if org else 0),
        ("유사 사업 이력", fitness.history.sample_size),
        ("평균 응찰 업체 수", fitness.competition.sample_size),
    ) if n < min_samples]
    if small:
        limits.append(f"표본 {min_samples}건 미만: {', '.join(small)}")
    return FitSummary(
        criteria=_criterion_facts(fitness, criteria),
        history=_history_facts(fitness.history),
        competition=_competition_facts(fitness.competition),
        limits=limits,
    )
