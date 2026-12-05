"""단계(자격 확인·RFP 분석·유사 공고 매칭·적합도 검토). 자격·RFP·적합도는 서브그래프로, 그래프 노드(workflow/graph.py)가 부른다.

서브그래프는 검증 → 재작업 루프와 판단 분기를 그래프에 드러낼 뿐, LLM 호출 순서·입력과 판정 로직은 이전 단계 함수와 같다(이슈 #21)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from functools import partial
from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from pydantic import BaseModel, Field

from agent.agents.eligibility.output import EligibilityDraft
from agent.agents.evidence import DraftEvidence
from agent.agents.matcher.output import MatchDraft
from agent.agents.requirements.output import REQUIREMENT_FIELDS, RequirementsDraft
from agent.agents.runner import AgentRunner
from agent.agents.verifier.output import VerifyItem, VerifyResult
from agent.flow.aggregate import aggregate_cases
from agent.flow.assemble import FIELD_LABELS, OPINION_LABEL, api_budget, build_fitness, build_rfp_summary, doc_period, score_reason
from agent.flow.score import compute_score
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
QUOTE_MISSING = "인용 문장이 해당 쪽에 없음"
QUOTE_HINT = " (원문 한 문장을 그대로 인용할 것. '…'로 줄이지 말 것)"  # LLM 재작업 지시. 담당자 질문에는 넣지 않는다
STAGE_MESSAGES = {
    Stage.ELIGIBILITY: "자격 확인 중",
    Stage.RFP_ANALYSIS: "제안요청서 분석 중",
    Stage.FITNESS: "적합도 검토 중",
}


class ReviewState(BaseModel):
    """그래프 종료 State를 결과 조립(AgentService._result)에 넘기는 모양. workflow/result_adapter.py가 만든다."""
    request: AnalyzeRequest | None = None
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
            failed.append(VerifyResult(key=key, result="MISMATCH", reason=QUOTE_MISSING + QUOTE_HINT))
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


class EligibilityState(TypedDict, total=False):
    """자격 확인 서브그래프 State. 초안·실패 목록·재작업 횟수는 여기에만 두고 바깥 WorkflowState에는 결과만 넘긴다."""
    request: AnalyzeRequest
    docs: list[ParsedDocument]
    human_notes: list[str]
    qualification_pages: list[dict] | None
    precedents: list[dict] | None
    agent_input: dict  # runner.judge_eligibility에 1차·재작업 모두 같은 입력을 넘긴다
    draft: EligibilityDraft
    failed: list[VerifyResult]  # 인용 대조·근거 검증 실패
    gaps: list[VerifyResult]  # 근거를 비운 행: 재작업만 시키고 판정은 가드가 정한다
    redo: set[str]  # 재작업을 시킨 행
    taken: set[str] | None  # 재작업에서 새로 받은 행. None이면 1차 초안(전부 검증)
    reworks: int
    restriction_review: dict
    eligibility: Eligibility
    is_sw_project: bool | None
    sw_basis: str


def _route_documents(s: EligibilityState) -> str:
    core = [x for x in s["docs"] if x.ok and x.kind is not AttachmentKind.ETC]
    return "draft" if core else "no_documents"


def _eligibility_no_documents(s: EligibilityState) -> dict:
    """G5 / 보류-3: 공고서·제안요청서를 받지 못하면 Agent 없이 사람 확인."""
    _nlog(s["request"].notice_id, "공고서·제안요청서를 받지 못함 → 사람 확인 대기 (보류-3)", level=logging.WARNING)
    return {"eligibility": no_documents_eligibility(s["request"], s["docs"]), "is_sw_project": None, "sw_basis": ""}


def _eligibility_draft(s: EligibilityState, deps: FlowDeps) -> dict:
    """선례를 고르고 자격 판정 Agent 1차 초안을 받는다. 인용은 원문 문장으로 보정한다."""
    request, docs, human_notes, precedents = s["request"], s["docs"], s["human_notes"], s.get("precedents")
    nid, k = request.notice_id, deps.knowledge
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
    agent_input = dict(request=request, docs=docs, knowledge=k, cases=cases, human_notes=human_notes)
    if s.get("qualification_pages") is not None:
        agent_input["qualification_pages"] = s["qualification_pages"]
    draft = _fallback_restriction_quotes(
        _snap_quotes(deps.runner.judge_eligibility(feedback=[], **agent_input), docs, nid), docs, nid)
    _log_eligibility_draft(nid, draft, "1차")
    return {"agent_input": agent_input, "draft": draft, "taken": None, "reworks": 0}


def _eligibility_verify(s: EligibilityState, deps: FlowDeps) -> dict:
    """인용 대조(코드) → 근거 검증 Agent. 재작업 뒤에는 새로 받은 행만 다시 본다."""
    request, docs, draft, taken = s["request"], s["docs"], s["draft"], s.get("taken")
    nid = request.notice_id
    if taken is None:
        failed = _verify(deps.runner, docs, _eligibility_claims(draft, request), "eligibility", nid)
        return {"failed": failed, "gaps": evidence_gaps(draft, request)}
    # 재작업에서 받지 못한 행은 이전 실패를 그대로 둔다
    failed = [f for f in s["failed"] if f.key not in taken]
    failed += _verify(deps.runner, docs, _eligibility_claims(draft, request, taken), "eligibility", nid)
    gaps = [g for g in evidence_gaps(draft, request) if g.key in taken or g.key in s["redo"]]
    return {"failed": failed, "gaps": gaps}


def _route_eligibility_rework(s: EligibilityState, deps: FlowDeps) -> str:
    return "rework" if (s["failed"] or s["gaps"]) and s["reworks"] < deps.rework_limit else "restrictions"


def _eligibility_rework(s: EligibilityState, deps: FlowDeps) -> dict:
    """실패·누락 행만 다시 받아 바꾼다. 이미 통과한 행은 유지한다."""
    nid, docs, failed, gaps, i = s["request"].notice_id, s["docs"], s["failed"], s["gaps"], s["reworks"]
    redo = {f.key for f in failed + gaps}
    _nlog(nid, "근거 검증 실패 %d건, 근거 누락 %d건 → 자격 판정 재작업 %d회차 (해당 행만 교체)%s", len(failed), len(gaps),
          i + 1, "".join(f"\n  - {g.key}: {g.reason}" for g in gaps))
    reworked = _fallback_restriction_quotes(
        _snap_quotes(deps.runner.judge_eligibility(feedback=failed + gaps, **s["agent_input"]), docs, nid), docs, nid)
    _log_eligibility_draft(nid, reworked, f"재작업 {i + 1}회차")
    draft, taken = _merge_rework(s["draft"], reworked, redo)
    return {"draft": draft, "taken": taken, "redo": redo, "reworks": i + 1}


def _eligibility_restrictions(s: EligibilityState, deps: FlowDeps) -> dict:
    return {"restriction_review": _review_restrictions(deps.runner, s["request"], s["draft"], s["docs"])}


def _eligibility_guards(s: EligibilityState) -> dict:
    """판정은 코드가 정한다 (가드·지역 제한)."""
    request, draft = s["request"], s["draft"]
    e = apply_eligibility_guards(
        draft, request=request, docs=s["docs"], failed_keys={f.key for f in s["failed"]},
        restriction_review=s["restriction_review"]
    )
    _nlog(request.notice_id, "자격 확인 최종: %s%s%s", e.overall.value, "".join(
        f"\n  - {c.item_label}: {c.verdict.value} (일치={c.match.value if c.match else '-'}, "
        f"근거={c.evidence.label if c.evidence else '-'}{'' if not c.evidence or c.evidence.verified else ', 미검증'})"
        for c in e.conditions
    ), f"\n  사유: {e.waiting_reason or e.early_exit_reason}" if (e.waiting_reason or e.early_exit_reason) else "")
    return {"eligibility": e, "is_sw_project": draft.is_sw_project, "sw_basis": draft.sw_basis}


def eligibility_graph(deps: FlowDeps):
    """자격 확인 서브그래프: 초안 → 검증 → (실패 행 있고 재작업 횟수 남으면) 재작업 → 다시 검증 → 제한 문장 판단 → 가드."""
    g = StateGraph(EligibilityState)
    g.add_node("no_documents", _eligibility_no_documents)
    g.add_node("draft", partial(_eligibility_draft, deps=deps))
    g.add_node("verify", partial(_eligibility_verify, deps=deps))
    g.add_node("rework", partial(_eligibility_rework, deps=deps))
    g.add_node("restrictions", partial(_eligibility_restrictions, deps=deps))
    g.add_node("guards", _eligibility_guards)
    g.add_conditional_edges(START, _route_documents, ["draft", "no_documents"])
    g.add_edge("draft", "verify")
    g.add_conditional_edges("verify", partial(_route_eligibility_rework, deps=deps), ["rework", "restrictions"])
    g.add_edge("rework", "verify")
    g.add_edge("restrictions", "guards")
    g.add_edge("guards", END)
    g.add_edge("no_documents", END)
    return g.compile()


def judge_eligibility(
    deps: FlowDeps, request: AnalyzeRequest, docs: list[ParsedDocument], human_notes: list[str],
    qualification_pages: list[dict] | None = None, precedents: list[dict] | None = None,
) -> tuple[Eligibility, bool | None, str]:
    """자격 확인 서브그래프를 한 번 돌린다 (측정 스크립트·테스트용. 그래프 노드는 서브그래프를 직접 부른다).
    (Eligibility, SW 사업 판단, 그 근거)를 돌려준다.
    qualification_pages: 노드가 미리 구한 참가자격 근거(R1). 주어질 때만 runner에 넘긴다(없으면 원본 find_qualification_pages).
    precedents: 노드가 구한 R3 retrieve_for_agent 결과. None이면 기존 사례 선택(knowledge + 누출 방지), []이면 선례 없음.
    누출 방지는 R3 검색이 filters로 이미 걸었다."""
    out = eligibility_graph(deps).invoke({
        "request": request, "docs": docs, "human_notes": human_notes,
        "qualification_pages": qualification_pages, "precedents": precedents})
    return out["eligibility"], out["is_sw_project"], out["sw_basis"]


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


class RfpState(TypedDict, total=False):
    """제안요청서 분석 서브그래프 State. 초안·실패 목록·재작업 횟수는 여기에만 둔다."""
    request: AnalyzeRequest
    docs: list[ParsedDocument]
    human_notes: list[str]
    is_sw_project: bool | None
    sw_basis: str
    rfp_text: str | None
    agent_input: dict
    draft: RequirementsDraft
    failed: list[VerifyResult]
    reworks: int
    rfp_summary: RfpSummary
    questions: list[Question]


def _rfp_draft(s: RfpState, deps: FlowDeps) -> dict:
    request, docs = s["request"], s["docs"]
    agent_input = dict(request=request, docs=docs, knowledge=deps.knowledge, human_notes=s["human_notes"])
    if s.get("rfp_text") is not None:
        agent_input["rfp_text"] = s["rfp_text"]
    rfp_ok = any(x.ok and x.kind is AttachmentKind.RFP for x in docs)
    _nlog(request.notice_id, "제안요청서 %s", "파싱 성공" if rfp_ok else "없음 또는 파싱 실패 → 공고서로 분석 (기재 없음 항목이 많을 수 있음)",
          level=logging.INFO if rfp_ok else logging.WARNING)
    return {"agent_input": agent_input, "draft": deps.runner.analyze_requirements(feedback=[], **agent_input),
            "reworks": 0}


def _rfp_verify(s: RfpState, deps: FlowDeps) -> dict:
    request, docs = s["request"], s["docs"]
    return {"failed": _verify(deps.runner, docs, _requirement_claims(s["draft"], request, docs), "requirements",
                              request.notice_id)}


def _route_rfp_rework(s: RfpState, deps: FlowDeps) -> str:
    return "rework" if s["failed"] and s["reworks"] < deps.rework_limit else "summarize"


def _rfp_rework(s: RfpState, deps: FlowDeps) -> dict:
    """제안요청서 분석은 초안 전체를 다시 받는다 (자격 확인과 달리 행 단위 교체 없음)."""
    i = s["reworks"]
    _nlog(s["request"].notice_id, "근거 검증 실패 %d건 → 제안요청서 분석 재작업 %d회차", len(s["failed"]), i + 1)
    return {"draft": deps.runner.analyze_requirements(feedback=s["failed"], **s["agent_input"]), "reworks": i + 1}


def _rfp_summarize(s: RfpState) -> dict:
    """요약 조립·SW 사업 판단(코드), 검증에 실패한 항목은 담당자 질문으로 남긴다. 질문 번호는 아직 없다."""
    request, docs, failed = s["request"], s["docs"], s["failed"]
    nid = request.notice_id
    summary = build_rfp_summary(s["draft"], docs, request.notice)
    sw, sw_where = sw_project(request.notice, s.get("is_sw_project"), s.get("sw_basis", ""))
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
            Question(question_id="", question=f"제안요청서 '{FIELD_LABELS.get(f.key, f.key).removeprefix('② ')}' 근거를 원문에서 "
                                                  f"확인해 주세요: {f.reason.removesuffix(QUOTE_HINT)}",
                     source_item=f.key)
        )
    return {"rfp_summary": summary, "questions": questions}


def rfp_graph(deps: FlowDeps):
    """제안요청서 분석 서브그래프: 초안 → 검증 → (실패 있고 재작업 횟수 남으면) 재작업 → 다시 검증 → 요약."""
    g = StateGraph(RfpState)
    g.add_node("draft", partial(_rfp_draft, deps=deps))
    g.add_node("verify", partial(_rfp_verify, deps=deps))
    g.add_node("rework", partial(_rfp_rework, deps=deps))
    g.add_node("summarize", _rfp_summarize)
    g.add_edge(START, "draft")
    g.add_edge("draft", "verify")
    g.add_conditional_edges("verify", partial(_route_rfp_rework, deps=deps), ["rework", "summarize"])
    g.add_edge("rework", "verify")
    g.add_edge("summarize", END)
    return g.compile()


def analyze_requirements(
    deps: FlowDeps, request: AnalyzeRequest, docs: list[ParsedDocument], human_notes: list[str],
    is_sw_project: bool | None, sw_basis: str, rfp_text: str | None = None,
) -> tuple[RfpSummary, list[Question]]:
    """제안요청서 분석 서브그래프를 한 번 돌린다 (측정 스크립트·테스트용). (요약, 근거 확인 질문)을 돌려준다.
    rfp_text: 노드가 미리 구한 문서 입력(R1 rfp_context). 주어질 때만 runner에 넘긴다(없으면 원본 documents_text)."""
    out = rfp_graph(deps).invoke({
        "request": request, "docs": docs, "human_notes": human_notes, "is_sw_project": is_sw_project,
        "sw_basis": sw_basis, "rfp_text": rfp_text})
    return out["rfp_summary"], out["questions"]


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
    summaries: dict[str, str] = field(default_factory=dict)  # 공고번호 → R2 과업 요약 (적합도 유사 공고 비교에 씀)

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
    """유사 공고 매칭 단계 (LangGraph 노드가 부른다).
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
    return Matching(draft=draft, results=results, candidates=rows, r2_ids=ids, summaries=summaries or {})


class FitnessState(TypedDict, total=False):
    """적합도 서브그래프 State. 기준 판정 초안·과거 이력은 여기에만 둔다."""
    request: AnalyzeRequest
    docs: list[ParsedDocument]
    eligibility: Eligibility
    rfp_summary: RfpSummary
    is_sw_project: bool | None
    sw_basis: str
    human_notes: list[str]
    matching: Matching
    suitability_refs: list[dict] | None
    history: object  # aggregate_cases 결과 (과거 이력·경쟁)
    competition: object
    rules: dict  # 공고 정보로 코드가 정한 기준
    draft: FitnessDraft
    picked: set[str]  # 적합도 Agent가 유사 사업으로 고른 공고번호
    fitness: Fitness
    questions: list[Question]


def _fitness_criteria(s: FitnessState, deps: FlowDeps) -> dict:
    """과거 이력 집계·코드 판정 뒤 남은 기준을 적합도 Agent가 판정한다."""
    d, req, matching, suitability_refs = deps, s["request"], s["matching"], s.get("suitability_refs")
    nid, rfp_summary, results = req.notice_id, s["rfp_summary"], matching.results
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
    rules = judge_by_rules(req.notice, rfp_summary, s.get("is_sw_project"), s.get("sw_basis", ""))
    _nlog(nid, "적합도 기준 코드 판정 %d건:%s", len(rules), "".join(
        f"\n  - {name}: {j.result.value} | {j.basis}" for name, j in rules.items()
    ))
    by_no = {r.bid_no: r for r in [*results, *matching.candidates]}  # R2 후보는 개찰결과가 없어도 남긴다
    similar = [(by_no[m.bid_no], m.why_similar) for m in matching.draft.similar if m.bid_no in by_no]
    references = reference_notes(suitability_refs) if suitability_refs else {}
    if suitability_refs is not None:
        _nlog(nid, "R2 적합도 참고 %d건 중 검수된 분야 값 있음 %d건", len(suitability_refs), len(references))
    kw = {"references": references} if references else {}  # 참고가 없으면 runner 호출이 원본과 같다
    picked = {r.bid_no for r, _ in similar}
    if summaries := {no: x for no, x in matching.summaries.items() if no in picked}:
        kw["summaries"] = summaries
    draft = d.runner.review_fitness(
        request=req, requirements=rfp_summary, eligibility=s["eligibility"], knowledge=d.knowledge,
        cases=cases, history=history, competition=competition, human_notes=s["human_notes"], decided=rules,
        similar=similar, **kw,
    )
    draft = mark_vat_unknown_criteria(draft, d.knowledge.criteria, rules)
    _nlog(nid, "적합도 Agent 요약(화면에는 점수 근거를 씀): %s", draft.opinion_summary)
    return {"history": history, "competition": competition, "rules": rules, "draft": draft, "picked": picked}


def _fitness_score(s: FitnessState, deps: FlowDeps) -> dict:
    """점수·등급은 코드가 계산한다. 확인 질문도 여기서 만든다 (번호는 아직 없다)."""
    fitness, questions = build_fitness(s["draft"], deps.knowledge.criteria, s["history"], s["competition"],
                                       s["matching"].results, s["docs"], s["rules"], allowed=s["picked"])
    return {"fitness": fitness, "questions": questions}


def _fitness_summary(s: FitnessState, deps: FlowDeps) -> dict:
    return {"fitness": _interpret(deps, s["request"], s["rfp_summary"], s["eligibility"], s["fitness"])}


def fitness_graph(deps: FlowDeps):
    """적합도 서브그래프: 기준 판정(LLM) → 점수(코드) → 해석(LLM, 실패하면 점수 근거만)."""
    g = StateGraph(FitnessState)
    g.add_node("criteria", partial(_fitness_criteria, deps=deps))
    g.add_node("score", partial(_fitness_score, deps=deps))
    g.add_node("summary", partial(_fitness_summary, deps=deps))
    g.add_edge(START, "criteria")
    g.add_edge("criteria", "score")
    g.add_edge("score", "summary")
    g.add_edge("summary", END)
    return g.compile()


def review_fitness(
    deps: FlowDeps, request: AnalyzeRequest, docs: list[ParsedDocument], eligibility: Eligibility,
    rfp_summary: RfpSummary, is_sw_project: bool | None, sw_basis: str, human_notes: list[str], matching: Matching,
    suitability_refs: list[dict] | None = None,
) -> tuple[Fitness, list[Question]]:
    """적합도 서브그래프를 한 번 돌린다 (테스트용). (적합도, 확인 질문)을 돌려준다. 질문 번호는 아직 없다.
    suitability_refs: 노드가 구한 R2 get_suitability_references 결과. 검수된 분야 값만 참고로 붙는다."""
    out = fitness_graph(deps).invoke({
        "request": request, "docs": docs, "eligibility": eligibility, "rfp_summary": rfp_summary,
        "is_sw_project": is_sw_project, "sw_basis": sw_basis, "human_notes": human_notes, "matching": matching,
        "suitability_refs": suitability_refs})
    return out["fitness"], out["questions"]


def _interpret(d: FlowDeps, req: AnalyzeRequest, rfp_summary: RfpSummary, eligibility: Eligibility,
               fitness: Fitness) -> Fitness:
    """점수·등급이 정해진 뒤 LLM이 담당자용 해석을 쓴다. 실패하면 코드가 쓴 점수 근거를 그대로 둔다(분석은 계속)."""
    nid, score_text = req.notice_id, fitness.opinion_summary
    reason = score_reason(compute_score(fitness.criteria, fitness.history, provisional=False))  # 점수 이유는 코드가
    try:
        text = d.runner.summarize_fitness(request=req, requirements=rfp_summary, eligibility=eligibility,
                                          fitness=fitness.model_copy(update={"opinion_summary": reason}),
                                          grade=OPINION_LABEL[fitness.opinion]).summary.strip()
    except Exception as exc:  # noqa: BLE001 해석은 보조 문장이라 실패해도 점수 근거로 대신한다
        _nlog(nid, "적합도 해석 요약 실패, 점수 근거로 대신함: %s", exc, level=logging.WARNING)
        return fitness
    _nlog(nid, "적합도 점수 근거: %s\n  해석: %s", score_text, text)
    return fitness.model_copy(update={"opinion_summary": f"{reason} {text}".strip()})
