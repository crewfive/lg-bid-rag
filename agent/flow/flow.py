"""BidReviewFlow: 내부 단계(설계 3-1)를 CrewAI Flow로 연결한다. 밖에는 3단계로만 보인다."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Callable

from crewai.flow.flow import Flow, FlowState, listen, or_, router, start
from pydantic import Field, PrivateAttr

from agent.agents.eligibility.output import EligibilityDraft
from agent.agents.evidence import DraftEvidence
from agent.agents.matcher.output import MatchDraft
from agent.agents.requirements.output import REQUIREMENT_FIELDS, RequirementsDraft
from agent.agents.runner import AgentRunner
from agent.agents.verifier.output import VerifyItem, VerifyResult
from agent.flow.aggregate import aggregate_cases
from agent.flow.assemble import api_budget, build_fitness, build_rfp_summary, doc_period
from agent.flow.criteria_rules import judge_by_rules, mark_vat_unknown, sw_project
from agent.agents.fitness.output import FitnessDraft
from agent.flow.rag_inputs import candidate_rows, precedent_cases, reference_notes
from agent.flow.guards import (
    DOC_SOURCES,
    apply_eligibility_guards,
    code_judged,
    condition_key,
    evidence_gaps,
    is_absence_claim,
    RESTRICTION_WORDS,
    has_hard_restriction,
    restriction_quote_fallback,
    needs_restriction_review,
    qualification_clause,
    sme_clause_clear,
    no_documents_eligibility,
    restriction_candidates,
    screen_value,
)
from agent.agents.verifier.output import RestrictionResult
from agent.knowledge.leakage import filter_bid_results, filter_eligibility_cases, filter_project_cases
from agent.knowledge.models import Knowledge
from contracts.schemas import (
    AnalyzeRequest,
    AttachmentKind,
    ConditionItem,
    Domain,
    EvidenceSource,
    Eligibility,
    Fitness,
    Overall,
    Question,
    RfpSummary,
    Stage,
    Status,
)
from agent.sources.bid_results import BidResult, BidResultSource
from agent.sources.documents import DocumentSource, ParsedDocument
from agent.tools.quote_check import check_quote, snap_quote

log = logging.getLogger(__name__)
MAX_CANDIDATES = 20
STAGE_MESSAGES = {
    Stage.ELIGIBILITY: "자격 확인 중",
    Stage.RFP_ANALYSIS: "제안요청서 분석 중",
    Stage.FITNESS: "적합도 검토 중",
}


class ReviewState(FlowState):
    request: AnalyzeRequest | None = None
    entry_stage: Stage = Stage.ELIGIBILITY
    human_notes: list[str] = Field(default_factory=list)
    stage: Stage = Stage.ELIGIBILITY  # 지금 수행 중인 외부 단계 (실패 시 error.stage)
    documents: list[ParsedDocument] = Field(default_factory=list)
    eligibility: Eligibility | None = None
    is_sw_project: bool | None = None  # 자격 확인 Agent의 SW 사업 판단. 세부품명으로 못 정할 때 뒤 단계가 쓴다
    sw_basis: str = ""
    rfp_summary: RfpSummary | None = None
    fitness: Fitness | None = None
    questions: list[Question] = Field(default_factory=list)
    outcome: Status | None = None
    bid_result_queried: bool = False


@dataclass
class FlowDeps:
    runner: AgentRunner
    doc_source: DocumentSource
    bid_source: BidResultSource
    knowledge: Knowledge
    progress: Callable[[Stage, str], None]
    rework_limit: int = 1


def _page_text(docs: list[ParsedDocument], file_id: str | None, page: int | None) -> str:
    doc = next((d for d in docs if d.file_id == file_id), None)
    return (doc.page_text(page) or "") if doc and page is not None else ""


def _verify(
    runner: AgentRunner, docs: list[ParsedDocument], claims: list[tuple[str, str, DraftEvidence | None]], context: str,
    notice_id: str = "-",
) -> list[VerifyResult]:
    """인용 대조(코드) → 통과한 것만 근거 검증 Agent. 실패 항목의 VerifyResult 목록을 돌려준다."""
    failed: list[VerifyResult] = []
    to_llm: list[VerifyItem] = []
    for key, claim, ev in claims:
        if ev is None or ev.source not in DOC_SOURCES:
            continue
        if not check_quote(docs, ev.file_id, ev.page, ev.quote):
            failed.append(VerifyResult(key=key, result="MISMATCH", reason="인용 문장이 해당 쪽에 없음 (원문 한 문장을 그대로 인용할 것. '…'로 줄이지 말 것)"))
            continue
        to_llm.append(
            VerifyItem(key=key, claim=claim, file_id=ev.file_id, page=ev.page, quote=ev.quote,
                       page_text=_page_text(docs, ev.file_id, ev.page))
        )
    if to_llm:
        result = runner.verify(items=to_llm, context=context)
        keys = {i.key for i in to_llm}
        failed += [r for r in result.results if r.key in keys and r.result != "PASS"]
    log.info("[%s] %s 근거 검증: 문서 근거 %d건 중 검증 Agent %d건, 실패 %d건%s", notice_id, context,
             len([c for c in claims if c[2] is not None and c[2].source in DOC_SOURCES]), len(to_llm), len(failed),
             "".join(f"\n  - {f.key}: {f.result} ({f.reason})" for f in failed))
    return failed


def _eligibility_claims(draft: EligibilityDraft, request: AnalyzeRequest, keys: set[str] | None = None):
    """keys가 있으면 그 행만 (재작업으로 새로 받은 행만 다시 검증). 코드가 판정한 행은 검증하지 않는다."""
    return [
        (condition_key(c), f"{c.item.value} {c.item_label or ''} 판정={c.verdict} 신호={','.join(c.signal_codes)} 내용={c.doc_text or ''}",
         c.evidence)
        for c in draft.conditions
        if (keys is None or condition_key(c) in keys) and not code_judged(c, request)
        and not is_absence_claim(c, draft)  # '제한 없음'은 뒷받침할 인용이 없어 의미 검증 대상이 아님 (가드가 문서 전체를 다시 확인)
    ]


def _snap_quotes(draft: EligibilityDraft, docs: list[ParsedDocument], notice_id: str) -> EligibilityDraft:
    """LLM이 원문을 몇 글자 바꿔 옮긴 인용을 원문 문장으로 바꾼다. 내용 판단은 뒤의 근거 검증 Agent가 한다."""
    conds = []
    for c in draft.conditions:
        ev = c.evidence
        snapped = snap_quote(docs, ev.file_id, ev.page, ev.quote) if ev and ev.source in DOC_SOURCES else None
        if snapped:
            text, ratio = snapped
            log.info("[%s] 인용 보정: %s 원문과 %.0f%% 일치 → 원문 문장으로 교체\n  - LLM: %s\n  - 원문: %s",
                     notice_id, condition_key(c), ratio * 100, ev.quote[:80], text[:80])
            c = c.model_copy(update={"evidence": ev.model_copy(update={"quote": text})})
        conds.append(c)
    return draft.model_copy(update={"conditions": conds})


def _fallback_restriction_quotes(draft: EligibilityDraft, docs: list[ParsedDocument], notice_id: str) -> EligibilityDraft:
    """대기업·중기간 '불가' 판정의 인용이 원문 대조에 실패하면, 문서 전체에서 확실한 제한 표현이 든 원문 문장으로 바꾼다.
    바꾼 문장도 뒤의 근거 검증 Agent가 다시 본다."""
    conds = []
    for c in draft.conditions:
        ev = c.evidence
        if (c.verdict == "INELIGIBLE" and c.item in RESTRICTION_WORDS and ev and ev.source in DOC_SOURCES
                and not check_quote(docs, ev.file_id, ev.page, ev.quote)):
            hit = restriction_quote_fallback(c.item, docs)
            if hit is not None:
                src = EvidenceSource.RFP if hit.kind is AttachmentKind.RFP else EvidenceSource.NOTICE_DOC
                log.info("[%s] 인용 대체: %s 원문 대조 실패 → 문서 전체에서 찾은 제한 문장 (%s p.%s)\n  - LLM: %s\n  - 원문: %s",
                         notice_id, condition_key(c), hit.file_id, hit.page, (ev.quote or "")[:80], hit.text[:80])
                c = c.model_copy(update={"evidence": ev.model_copy(update={
                    "source": src, "file_id": hit.file_id, "page": hit.page, "quote": hit.text})})
        conds.append(c)
    return draft.model_copy(update={"conditions": conds})


def _merge_rework(prev: EligibilityDraft, new: EligibilityDraft, redo: set[str]) -> tuple[EligibilityDraft, set[str]]:
    """재작업 결과에서 다시 하라고 한 행만 가져오고, 이미 통과한 행은 이전 것을 유지한다.

    재작업 때 LLM이 멀쩡하던 행의 인용까지 바꿔 버리는 것을 막는다. (병합 결과, 새로 받은 행 key)
    """
    new_by_key = {condition_key(c): c for c in new.conditions}
    prev_keys = {condition_key(c) for c in prev.conditions}
    conds = [new_by_key.get(condition_key(c), c) if condition_key(c) in redo else c for c in prev.conditions]
    added = [c for k, c in new_by_key.items() if k not in prev_keys]
    taken = {k for k in redo if k in new_by_key} | {condition_key(c) for c in added}
    return new.model_copy(update={"conditions": conds + added}), taken


def _requirement_claims(draft: RequirementsDraft, request: AnalyzeRequest, docs: list[ParsedDocument]):
    out = []
    for f in REQUIREMENT_FIELDS:
        if f == "budget" and api_budget(request.notice) is not None:
            continue  # API 금액을 그대로 쓰므로 LLM 금액은 검증·재작업 대상이 아님
        if f == "period" and doc_period(docs) is not None:
            continue  # 문서의 기간 줄을 코드가 그대로 쓰므로 LLM 기간은 검증·재작업 대상이 아님
        item = getattr(draft, f)
        text = f"{item.amount}원" if f == "budget" else item.text
        out.append((f, f"{f}: {text}", item.evidence))
    return out


_WORD = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_STOP = {"2026년", "2025년", "구축", "사업", "용역", "수립", "위한", "통한", "및"}


def select_candidates(request: AnalyzeRequest, results: list[BidResult]) -> list[BidResult]:
    """유사 공고 후보: 같은 수요기관 또는 공고명 단어가 겹치는 과거 공고 (최대 20건)."""
    words = set(_WORD.findall(request.notice.name)) - _STOP
    org = request.notice.demand_org or request.notice.org  # 개찰결과의 org는 수요기관
    scored = []
    for r in results:
        if r.bid_no == request.notice.bid_no:
            continue
        score = (3 if r.org == org else 0) + len(words & set(_WORD.findall(r.name)))
        if score:
            scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], x[1].posted_at))
    return [r for _, r in scored[:MAX_CANDIDATES]]


def _nlog(notice_id: str, msg: str, *args, level: int = logging.INFO) -> None:
    log.log(level, "[%s] " + msg, notice_id, *args)


def judge_eligibility(
    deps: FlowDeps, request: AnalyzeRequest, docs: list[ParsedDocument], human_notes: list[str],
    qualification_pages: list[dict] | None = None, precedents: list[dict] | None = None,
) -> tuple[Eligibility, bool | None, str]:
    """자격 확인 단계 (Flow와 LangGraph 노드가 같이 쓴다). (Eligibility, SW 사업 판단, 그 근거)를 돌려준다.
    qualification_pages: 노드가 미리 구한 참가자격 근거(R1). 주어질 때만 runner에 넘긴다(없으면 원본 find_qualification_pages).
    precedents: 노드가 구한 R3 retrieve_for_agent 결과. None이면 기존 사례 선택(knowledge + 누출 방지), []이면 선례 없음.
    누출 방지는 R3 검색이 filters로 이미 걸었다."""
    d, nid = deps, request.notice_id
    core = [x for x in docs if x.ok and x.kind is not AttachmentKind.ETC]
    if not core:  # G5 / 보류-3
        _nlog(nid, "공고서·제안요청서를 받지 못함 → 사람 확인 대기 (보류-3)", level=logging.WARNING)
        return no_documents_eligibility(request, docs), None, ""
    k = d.knowledge
    if precedents is None:
        cases = filter_eligibility_cases(
            k.eligibility_cases, mode=request.mode, bid_no=request.notice.bid_no, posted_at=request.notice.posted_at,
        )
        _nlog(nid, "자격 사례 %d/%d건 사용 (누출 방지 %s), 담당자 메모 %d건", len(cases), len(k.eligibility_cases),
              request.mode.value, len(human_notes))
    else:
        cases, skipped = precedent_cases(precedents)
        _nlog(nid, "R3 선례 %d/%d건 사용 %s, 담당자 메모 %d건%s", len(cases), len(precedents),
              [x for x in (h["id"] for h in precedents) if x not in {y["id"] for y in skipped}], len(human_notes), "".join(
            f"\n  - 뺌 {x['id']}: {x['reference_status']} (빠진 필드 {x['case_missing_fields']})" for x in skipped))
        if precedents and not cases:
            _nlog(nid, "R3 검색 성공, Agent 입력 자료 미준비 (선례 없이 진행)", level=logging.WARNING)
    kwargs = dict(request=request, docs=docs, knowledge=k, cases=cases, human_notes=human_notes)
    if qualification_pages is not None:
        kwargs["qualification_pages"] = qualification_pages
    draft = _fallback_restriction_quotes(_snap_quotes(d.runner.judge_eligibility(feedback=[], **kwargs), docs, nid), docs, nid)
    _log_eligibility_draft(nid, draft, "1차")
    failed = _verify(d.runner, docs, _eligibility_claims(draft, request), "eligibility", nid)
    gaps = evidence_gaps(draft, request)  # 근거를 비운 행: 재작업만 시키고 판정은 가드가 정한다
    for i in range(d.rework_limit):
        if not (failed or gaps):
            break
        redo = {f.key for f in failed + gaps}
        _nlog(nid, "근거 검증 실패 %d건, 근거 누락 %d건 → 자격 판정 재작업 %d회차 (해당 행만 교체)%s", len(failed), len(gaps),
              i + 1, "".join(f"\n  - {g.key}: {g.reason}" for g in gaps))
        reworked = _fallback_restriction_quotes(
            _snap_quotes(d.runner.judge_eligibility(feedback=failed + gaps, **kwargs), docs, nid), docs, nid)
        _log_eligibility_draft(nid, reworked, f"재작업 {i + 1}회차")
        draft, taken = _merge_rework(draft, reworked, redo)
        # 재작업에서 받지 못한 행은 이전 실패를 그대로 둔다
        failed = [f for f in failed if f.key not in taken]
        failed += _verify(d.runner, docs, _eligibility_claims(draft, request, taken), "eligibility", nid)
        gaps = [g for g in evidence_gaps(draft, request) if g.key in taken or g.key in redo]
    review = _review_restrictions(d.runner, request, draft, docs)
    e = apply_eligibility_guards(
        draft, request=request, docs=docs, failed_keys={f.key for f in failed}, restriction_review=review
    )
    _nlog(nid, "자격 확인 최종: %s%s%s", e.overall.value, "".join(
        f"\n  - {c.item_label}: {c.verdict.value} (일치={c.match.value if c.match else '-'}, "
        f"근거={c.evidence.label if c.evidence else '-'}{'' if not c.evidence or c.evidence.verified else ', 미검증'})"
        for c in e.conditions
    ), f"\n  사유: {e.waiting_reason or e.early_exit_reason}" if (e.waiting_reason or e.early_exit_reason) else "")
    return e, draft.is_sw_project, draft.sw_basis


def _review_restrictions(
    runner: AgentRunner, req: AnalyzeRequest, draft: EligibilityDraft, docs: list[ParsedDocument]
) -> dict[ConditionItem, RestrictionResult]:
    """자체공고 대기업·중기간 행: 코드가 문서 전체에서 '대기업'·'중소기업' 문장을 뽑고, 있으면 그 문장만
    근거 검증 Agent에게 보여 줘 참여 제한 문장인지 묻는다. 문장이 없으면 Agent를 부르지 않는다 (가드가 바로 가능)."""
    nid = req.notice_id
    groups: dict[str, list[tuple[str, str]]] = {}
    for c in draft.conditions:
        if not needs_restriction_review(c, screen_value(req, c.item), docs):
            continue
        cands = restriction_candidates(c.item, docs)
        _nlog(nid, "제한 문장 후보 %s: %d개%s", c.item.value, len(cands), "".join(
            f"\n  - [{x.sid}] {x.file_id} p.{x.page}: {x.text[:80]}" for x in cands))
        if cands and not has_hard_restriction(c.item, cands) and not sme_clause_clear(c.item, docs):
            # 한정이 분명한 문장이 있거나(불가-3), 참가자격 조항에 중소기업이 없으면(가능) Agent 없이 코드가 정한다
            groups[c.item.value] = [(x.sid, x.text) for x in cands]
    if not groups:
        return {}
    try:
        clause = qualification_clause(docs)
        _nlog(nid, "제한 문장 판단에 함께 보낸 참가자격 조항: %s", clause[:200] or "(찾지 못함)")
        draft_review = runner.check_restrictions(groups=groups, clause=clause)
    except Exception as exc:  # noqa: BLE001 판단 실패는 사람 확인으로 둔다
        _nlog(nid, "제한 문장 판단 실패 → 사람 확인 유지: %s", exc, level=logging.WARNING)
        return {}
    out = {ConditionItem(r.item): r for r in draft_review.results if r.item in groups}
    _nlog(nid, "제한 문장 판단 (근거 검증 Agent):%s", "".join(
        f"\n  - {k.value}: {'제한 있음 ' + (r.sentence_id or '') if r.restricted else '제한 없음'} | {r.reason}"
        for k, r in out.items()))
    return out


def _log_eligibility_draft(notice_id: str, draft: EligibilityDraft, label: str) -> None:
    _nlog(notice_id, "자격 판정 Agent %s 출력: SW 사업=%s, 참가자격 조항 전체 읽음=%s, 제안요청서 확인=%s%s", label,
          draft.is_sw_project, draft.requirement_clause_fully_parsed, draft.rfp_checked, "".join(
        f"\n  - {c.item.value}: {c.verdict} 신호={','.join(c.signal_codes) or '-'} 근거="
        + (f"{c.evidence.source} {c.evidence.file_id or ''} p.{c.evidence.page} \"{(c.evidence.quote or '')[:60]}\""
           if c.evidence and c.evidence.source else ("출처 인식 실패" if c.evidence else "-"))
        + f" | {c.reasoning or ''}"
        for c in draft.conditions
    ))


def analyze_requirements(
    deps: FlowDeps, request: AnalyzeRequest, docs: list[ParsedDocument], human_notes: list[str],
    is_sw_project: bool | None, sw_basis: str, rfp_text: str | None = None,
) -> tuple[RfpSummary, list[Question]]:
    """제안요청서 분석 단계 (Flow와 LangGraph 노드가 같이 쓴다). (요약, 근거 확인 질문)을 돌려준다. 질문 번호는 아직 없다.
    rfp_text: 노드가 미리 구한 문서 입력(R1 rfp_context). 주어질 때만 runner에 넘긴다(없으면 원본 documents_text)."""
    d, nid = deps, request.notice_id
    kwargs = dict(request=request, docs=docs, knowledge=d.knowledge, human_notes=human_notes)
    if rfp_text is not None:
        kwargs["rfp_text"] = rfp_text
    rfp_ok = any(x.ok and x.kind is AttachmentKind.RFP for x in docs)
    _nlog(nid, "제안요청서 %s", "파싱 성공" if rfp_ok else "없음 또는 파싱 실패 → 공고서로 분석 (기재 없음 항목이 많을 수 있음)",
          level=logging.INFO if rfp_ok else logging.WARNING)
    draft = d.runner.analyze_requirements(feedback=[], **kwargs)
    failed = _verify(d.runner, docs, _requirement_claims(draft, request, docs), "requirements", nid)
    for i in range(d.rework_limit):
        if not failed:
            break
        _nlog(nid, "근거 검증 실패 %d건 → 제안요청서 분석 재작업 %d회차", len(failed), i + 1)
        draft = d.runner.analyze_requirements(feedback=failed, **kwargs)
        failed = _verify(d.runner, docs, _requirement_claims(draft, request, docs), "requirements", nid)
    summary = build_rfp_summary(draft, docs, request.notice)
    sw, sw_where = sw_project(request.notice, is_sw_project, sw_basis)
    domains = [x for x in summary.domains if x is not Domain.NON_SW] + ([Domain.NON_SW] if sw is False else [])
    summary = summary.model_copy(update={"domains": domains})  # SW가 아닌 용역 분야는 C3와 같은 판정을 쓴다
    _nlog(nid, "SW 사업 판단: %s (%s)", sw, sw_where or "판단 근거 없음")
    _nlog(nid, "제안요청서 요약: 분야=%s%s", [x.value for x in summary.domains] or "-", "".join(
        f"\n  - {f}: "
        + (f"{item.amount}원" if f == "budget" else (item.text or "")[:60])
        + f" | 근거={item.evidence.label if item.evidence else '-'}"
        + ("" if not item.evidence or item.evidence.verified else " (미검증)")
        for f in REQUIREMENT_FIELDS for item in [getattr(summary, f)]
    ))
    questions = []
    for f in failed:
        item = getattr(summary, f.key)
        if item.evidence is not None:
            summary = summary.model_copy(
                update={f.key: item.model_copy(update={"evidence": item.evidence.model_copy(update={"verified": False})})}
            )
        questions.append(
            Question(question_id="", question=f"제안요청서 '{f.key}' 항목의 근거 확인 필요: {f.reason}",
                     source_item=f.key)
        )
    return summary, questions


def mark_vat_unknown_criteria(draft: FitnessDraft, criteria, decided: dict) -> FitnessDraft:
    """코드가 판정하지 못해 LLM이 판정한 금액 기준의 근거에 '부가세 미확인'을 붙인다(runner와 무관)."""
    names = {c.criterion_id: c.name for c in criteria if c.name not in decided}
    return draft.model_copy(update={"criteria": [
        d.model_copy(update={"basis": mark_vat_unknown(names.get(d.criterion_id, ""), d.basis)}) for d in draft.criteria
    ]})


@dataclass
class Matching:
    """유사 공고 매칭 결과. review_fitness가 받는다."""

    draft: MatchDraft
    results: list[BidResult]  # 개찰결과 (과거 이력·경쟁 통계, 직전 낙찰자)
    candidates: list[BidResult]  # 매칭 Agent에 보인 후보
    r2_ids: dict[str, str] = field(default_factory=dict)  # 공고번호 → R2 결과 id (R2 후보를 썼을 때만)

    @property
    def selected_ids(self) -> list[str]:
        """R2 적합도 참고 조회(get_suitability_references)에 넘길 id: 매칭이 고른 R2 후보만."""
        return [self.r2_ids[m.bid_no] for m in self.draft.similar if m.bid_no in self.r2_ids]

    @property
    def candidate_ids(self) -> list[str]:
        """get_suitability_references의 allowed_candidate_ids."""
        return list(self.r2_ids.values())


def match_candidates(
    deps: FlowDeps, request: AnalyzeRequest, rfp_summary: RfpSummary, candidates: list[dict] | None = None,
) -> Matching:
    """유사 공고 매칭 단계 (Flow와 LangGraph 노드가 같이 쓴다).
    candidates: 노드가 구한 R2 retrieve_candidates 결과. None이면 기존 후보 방식(select_candidates), []이면 후보 없음."""
    d, nid = deps, request.notice_id
    n = request.notice
    results = filter_bid_results(d.bid_source.search(before=n.posted_at.date()),
                                 mode=request.mode, bid_no=n.bid_no, posted_at=n.posted_at)
    summaries, ids = None, {}
    if candidates is None:
        rows = select_candidates(request, results)
        how = "기존 후보 방식"
    else:
        rows, summaries, ids = candidate_rows(candidates, results)
        how = f"R2 후보 {len(candidates)}건 중 개찰결과 있음 {sum(r.bid_no in {x.bid_no for x in results} for r in rows)}건"
    _nlog(nid, "개찰결과 %d건 조회 (공고일 %s 이전), 유사 공고 후보 %d건 (%s)%s", len(results),
          request.notice.posted_at.date(), len(rows), how, "" if rows else " → 유사 공고 매칭 Agent 생략")
    kw = {"summaries": summaries} if summaries else {}  # R2를 안 쓰면 runner 호출이 원본과 같다
    draft = d.runner.match_similar(request=request, requirements=rfp_summary, candidates=rows, **kw) if rows else MatchDraft()
    return Matching(draft=draft, results=results, candidates=rows, r2_ids=ids)


def review_fitness(
    deps: FlowDeps, request: AnalyzeRequest, docs: list[ParsedDocument], eligibility: Eligibility,
    rfp_summary: RfpSummary, is_sw_project: bool | None, sw_basis: str, human_notes: list[str], matching: Matching,
    suitability_refs: list[dict] | None = None,
) -> tuple[Fitness, list[Question]]:
    """적합도 검토 단계 (Flow와 LangGraph 노드가 같이 쓴다). (적합도, 확인 질문)을 돌려준다. 질문 번호는 아직 없다.
    suitability_refs: 노드가 구한 R2 get_suitability_references 결과. 검수된 분야 값만 참고로 붙는다."""
    d, nid = deps, request.notice_id
    req, results = request, matching.results
    # 대행 공고는 공고기관이 '조달청'이라 수요기관으로 비교한다
    history, competition = aggregate_cases(matching.draft, results, org=req.notice.demand_org or req.notice.org)
    _nlog(nid, "과거 이력: 표본 %d건, 동일 기관=%s, 유사 사업=%s / 경쟁: 표본 %d건, 평균 응찰 %s곳, 직전 낙찰자=%s",
          history.sample_size, history.same_org.model_dump() if history.same_org else None,
          history.similar_projects.model_dump() if history.similar_projects else None,
          competition.sample_size, competition.avg_bidders,
          competition.incumbent.name if competition.incumbent else None)
    cases = filter_project_cases(
        d.knowledge.project_cases, mode=req.mode, bid_no=req.notice.bid_no, posted_at=req.notice.posted_at
    )
    _nlog(nid, "기준표 사업 사례 %d/%d건 사용 (누출 방지 %s)", len(cases), len(d.knowledge.project_cases), req.mode.value)
    rules = judge_by_rules(req.notice, rfp_summary, is_sw_project, sw_basis)
    _nlog(nid, "적합도 기준 코드 판정 %d건:%s", len(rules), "".join(
        f"\n  - {name}: {j.result.value} | {j.basis}" for name, j in rules.items()
    ))
    by_no = {r.bid_no: r for r in [*results, *matching.candidates]}  # R2 후보는 개찰결과가 없어도 남긴다
    similar = [(by_no[m.bid_no], m.why_similar) for m in matching.draft.similar if m.bid_no in by_no]
    references = reference_notes(suitability_refs) if suitability_refs else {}
    if suitability_refs is not None:
        _nlog(nid, "R2 적합도 참고 %d건 중 검수된 분야 값 있음 %d건", len(suitability_refs), len(references))
    kw = {"references": references} if references else {}  # 참고가 없으면 runner 호출이 원본과 같다
    draft = d.runner.review_fitness(
        request=req, requirements=rfp_summary, eligibility=eligibility, knowledge=d.knowledge,
        cases=cases, history=history, competition=competition, human_notes=human_notes, decided=rules,
        similar=similar, **kw,
    )
    draft = mark_vat_unknown_criteria(draft, d.knowledge.criteria, rules)
    return build_fitness(draft, d.knowledge.criteria, history, competition, results, docs, rules,
                         allowed={r.bid_no for r, _ in similar})


class BidReviewFlow(Flow[ReviewState]):
    _deps: FlowDeps = PrivateAttr()

    def bind(self, deps: FlowDeps) -> "BidReviewFlow":
        self._deps = deps
        return self

    def _enter(self, stage: Stage) -> None:
        self.state.stage = stage
        self._log("===== %s 시작 =====", STAGE_MESSAGES[stage].removesuffix(" 중"))
        self._deps.progress(stage, STAGE_MESSAGES[stage])

    def _log(self, msg: str, *args, level: int = logging.INFO) -> None:
        log.log(level, "[%s] " + msg, self.state.request.notice_id, *args)

    @start()
    def parse_documents(self):
        if self.state.entry_stage is Stage.ELIGIBILITY:
            self._enter(Stage.ELIGIBILITY)
        self.state.documents = [self._deps.doc_source.fetch(a) for a in self.state.request.attachments]
        self._log("첨부 %d건 파싱 (진입 단계: %s)%s", len(self.state.documents), self.state.entry_stage.value, "".join(
            f"\n  - {d.file_id} [{d.kind.value}] {d.file_name}: "
            + (f"성공, {'쪽' if d.unit == 'page' else '구간'} {len(d.pages)}개" if d.ok else f"실패 ({d.fail_reason})")
            for d in self.state.documents
        ))

    @router(parse_documents)
    def route_entry(self):
        return {
            Stage.ELIGIBILITY: "eligibility",
            Stage.RFP_ANALYSIS: "requirements",
            Stage.FITNESS: "fitness",
        }[self.state.entry_stage]

    @listen("eligibility")
    def judge_eligibility(self):
        s = self.state
        s.eligibility, s.is_sw_project, s.sw_basis = judge_eligibility(self._deps, s.request, s.documents, s.human_notes)

    @router(judge_eligibility)
    def route_eligibility(self):
        overall = self.state.eligibility.overall
        if overall is Overall.ELIGIBLE:
            self._log("→ 자격 확인 통과, 제안요청서 분석으로 진행")
            return "eligible"
        if overall is Overall.INELIGIBLE:
            self._log("→ 참여 불가, 조기 종료 (EARLY_EXIT)")
            self.state.outcome = Status.EARLY_EXIT
            return "ineligible"
        self._log("→ 확인 필요, 사람 확인 대기 (WAITING_HUMAN)")
        self.state.outcome = Status.WAITING_HUMAN
        return "needs_human"

    @listen(or_("eligible", "requirements"))
    def analyze_requirements(self):
        self._enter(Stage.RFP_ANALYSIS)
        s = self.state
        s.rfp_summary, s.questions = analyze_requirements(
            self._deps, s.request, s.documents, s.human_notes, s.is_sw_project, s.sw_basis)

    @listen(or_(analyze_requirements, "fitness"))
    def review_fitness(self):
        self._enter(Stage.FITNESS)
        s, d = self.state, self._deps
        matching = match_candidates(d, s.request, s.rfp_summary)
        s.bid_result_queried = True
        fitness, questions = review_fitness(d, s.request, s.documents, s.eligibility, s.rfp_summary, s.is_sw_project,
                                            s.sw_basis, s.human_notes, matching)
        merged = s.questions + questions
        s.questions = [q.model_copy(update={"question_id": f"q{i}"}) for i, q in enumerate(merged, start=1)]
        s.fitness = fitness
        s.outcome = Status.DONE
        self._log("적합도 검토: 의견=%s, 확인 질문 %d건%s", fitness.opinion.value, len(s.questions), "".join(
            f"\n  - {c.criterion_id} {c.criterion}: {c.result.value} | {c.basis}" for c in fitness.criteria
        ))
