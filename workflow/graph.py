"""자격 확인·제안요청서 분석과 R2 후보 검색을 연결한 StateGraph."""

from functools import partial
from typing import Callable

from langgraph.graph import END, START, StateGraph

from agent.flow.flow import STAGE_MESSAGES, FlowDeps, eligibility_graph, fitness_graph, match_candidates, rfp_graph
from agent.knowledge.leakage import target_filters
from contracts.schemas import AnalysisResult, AnalyzeRequest, Eligibility, Overall, RfpSummary, Stage
from rag.common import RetrievalError

from .routing import ROUTES, route_eligibility
from .r1_node import prepare_r1_rfp_index, search_r1_qualification, search_r1_rfp
from .r2_node import get_r2_suitability_references, search_r2_candidates
from .r2_query import build_r2_query
from .r3_node import search_r3
from .state import WorkflowState


class WorkflowNodeError(Exception):
    """노드 실패 시 LangGraph가 반환하지 못한 실행 단계를 호출자에게 전달한다."""

    def __init__(self, stage: Stage, cause: Exception):
        self.stage = stage
        self.cause = cause
        super().__init__(f"{stage.value}: {cause}")


def _at_stage(node: Callable[..., dict], stage: Stage, sub=None) -> Callable[[WorkflowState], dict]:
    """sub: 노드가 부르는 서브그래프. run 본문이 sub를 직접 참조해야 get_graph(xray=True)가 안쪽 단계를 그린다."""
    def run(state: WorkflowState) -> dict:
        try:
            update = node(state) if sub is None else node(state, sub=sub)
        except Exception as exc:
            raise WorkflowNodeError(stage, exc) from exc
        return {**update, "stage": stage}
    return run


def _documents(state: WorkflowState, deps: FlowDeps) -> list:
    if "documents" in state:
        return state["documents"]
    return [deps.doc_source.fetch(a) for a in state["request"].attachments]


def _prepare_documents(state: WorkflowState, deps: FlowDeps) -> dict:
    return {"documents": _documents(state, deps)}


def _route_entry(state: WorkflowState) -> str:
    """Validate reused sections before entering a later stage."""
    try:
        stage = Stage(state.get("entry_stage", Stage.ELIGIBILITY))
    except ValueError as exc:
        raise ValueError("entry_stage must be ELIGIBILITY, RFP_ANALYSIS or FITNESS") from exc
    if stage is Stage.ELIGIBILITY:
        return "r1_qualification"
    try:
        eligibility = Eligibility.model_validate(state["eligibility"])
    except (KeyError, ValueError) as exc:
        raise ValueError(f"{stage.value} entry requires valid eligibility") from exc
    if eligibility.overall is not Overall.ELIGIBLE and not eligibility.unconfirmed:
        raise ValueError(f"{stage.value} entry requires eligible or unconfirmed eligibility")
    if stage is Stage.RFP_ANALYSIS:
        return "r1_rfp_index"
    try:
        RfpSummary.model_validate(state["rfp_summary"])
    except (KeyError, ValueError) as exc:
        raise ValueError("FITNESS entry requires valid rfp_summary") from exc
    return "r2_candidates"


def build_initial_state(
    request: AnalyzeRequest, *, entry_stage: Stage = Stage.ELIGIBILITY,
    previous_result: AnalysisResult | None = None,
    eligibility: Eligibility | None = None,
    human_notes: list[str] | None = None,
) -> WorkflowState:
    """Build a fresh graph input from the sections needed by the selected stage.

    For HITL continuation, the service supplies already reviewed eligibility and notes.
    For reanalysis, previous_result supplies the sections retained by the old Flow.
    """
    if not isinstance(request, AnalyzeRequest):
        raise ValueError("request must be AnalyzeRequest")
    if previous_result is not None and not isinstance(previous_result, AnalysisResult):
        raise ValueError("previous_result must be AnalysisResult")
    if human_notes is not None and (not isinstance(human_notes, list)
                                    or any(not isinstance(note, str) for note in human_notes)):
        raise ValueError("human_notes must be a list of strings")
    try:
        stage = Stage(entry_stage)
    except ValueError as exc:
        raise ValueError("entry_stage must be ELIGIBILITY, RFP_ANALYSIS or FITNESS") from exc

    state: WorkflowState = {"request": request, "entry_stage": stage,
                            "human_notes": list(human_notes or [])}
    if stage is not Stage.ELIGIBILITY:
        retained = eligibility if eligibility is not None else (
            previous_result.eligibility if previous_result is not None else None)
        if retained is not None:
            state["eligibility"] = Eligibility.model_validate(retained).model_dump(mode="json")
        if stage is Stage.FITNESS and previous_result is not None and previous_result.rfp_summary is not None:
            state["rfp_summary"] = RfpSummary.model_validate(previous_result.rfp_summary)
        _route_entry(state)
    return state


def _filters(state: WorkflowState) -> dict:
    request = state["request"]
    return target_filters(mode=request.mode, bid_no=request.notice.bid_no,
                          posted_at=request.notice.posted_at)


def _r1_qualification(state: WorkflowState) -> dict:
    return search_r1_qualification(state, filters=_filters(state))


def _r3_precedents(state: WorkflowState, *, reference_path: str) -> dict:
    return search_r3(state, filters=_filters(state), reference_path=reference_path)


def _r1_rfp(state: WorkflowState) -> dict:
    return search_r1_rfp(state, filters=_filters(state))


def _r2_candidates(state: WorkflowState) -> dict:
    request = state["request"]
    query = build_r2_query(request.notice, state["rfp_summary"])
    if not query:
        return {"r2_query": "", "r2_candidates": [], "retrieval_status": {
            **state.get("retrieval_status", {}), "r2_candidates": {
                "outcome": "NOT_RUN", "attempts": 0, "error": None,
                "fallback": None, "reason": "no_usable_task_scope"}}}
    return {"r2_query": query, **search_r2_candidates(
        state, query=query, filters=_filters(state),
        # R2 색인의 agency는 수요기관이라 대행 공고(공고기관 '조달청')도 수요기관으로 찾는다
        agency=request.notice.demand_org or request.notice.org)}


def _route_r2(state: WorkflowState) -> str:
    found = state["retrieval_status"]["r2_candidates"]["outcome"] == "FOUND"
    return "r2_matching" if found else "bid_results"


def _r2_matching(state: WorkflowState, deps: FlowDeps) -> dict:
    """R2 후보가 없으면(bid_results 노드) 매칭 Agent 없이 개찰결과만 조회한다. 적합도가 이 결과로 동일 기관 이력(B)을 센다."""
    outcome = state["retrieval_status"]["r2_candidates"]["outcome"]
    candidates = state["r2_candidates"] if outcome == "FOUND" else []
    matching = match_candidates(deps, state["request"], state["rfp_summary"], candidates=candidates)
    return {"r2_matching": matching, "bid_result_queried": True, "workflow_step": "r2_matching"}


def _r2_references(state: WorkflowState, *, reference_path: str | None) -> dict:
    matching = state["r2_matching"]
    if matching.selected_ids and not reference_path:
        error = RetrievalError("R2", "config_error", "R2 reference_path is required")
        return {"r2_suitability_references": [], "retrieval_status": {
            **state.get("retrieval_status", {}), "r2_suitability_references": {
                "outcome": "FAILED", "attempts": 0, "error": error.to_state(), "fallback": None}}}
    return get_r2_suitability_references(
        state, selected_notices=matching.selected_ids, filters=_filters(state) if matching.selected_ids else {},
        reference_path=reference_path or "", allowed_candidate_ids=matching.candidate_ids)


def _fitness(state: WorkflowState, deps: FlowDeps, sub) -> dict:
    deps.progress(Stage.FITNESS, STAGE_MESSAGES[Stage.FITNESS])
    reference_status = state.get("retrieval_status", {}).get("r2_suitability_references", {})
    refs = state.get("r2_suitability_references", []) if reference_status.get("outcome") in {"FOUND", "EMPTY"} else None
    out = sub.invoke({
        "request": state["request"], "docs": _documents(state, deps),
        "eligibility": Eligibility.model_validate(state["eligibility"]), "rfp_summary": state["rfp_summary"],
        "is_sw_project": state.get("is_sw_project"), "sw_basis": state.get("sw_basis", ""),
        "human_notes": state.get("human_notes", []), "matching": state["r2_matching"], "suitability_refs": refs})
    fitness, questions = out["fitness"], out["questions"]
    combined = [*state.get("questions", []), *questions]
    return {"fitness": fitness, "questions": [
        question.model_copy(update={"question_id": f"q{i}"}) for i, question in enumerate(combined, 1)],
        "workflow_step": "fitness", "status": "DONE"}


def _eligibility(state: WorkflowState, deps: FlowDeps | None = None, sub=None) -> dict:
    if deps is None:  # 호출자가 검증된 Eligibility를 넣은 경우
        route_eligibility(state)
        return {}
    deps.progress(Stage.ELIGIBILITY, STAGE_MESSAGES[Stage.ELIGIBILITY])
    docs = _documents(state, deps)
    retrieval = state.get("retrieval_status", {})
    r1_outcome = retrieval.get("r1_qualification", {}).get("outcome")
    pages = state.get("r1_qualification_pages") if r1_outcome in {"FOUND", "EMPTY"} else None
    precedents = state.get("r3_hits", []) if "r3" in retrieval else None
    selected_status = dict(retrieval.get("r1_qualification", {}))
    if selected_status:
        selected_status["fallback"] = (
            "original_qualification_pages_selected" if pages is None else None
        )
    out = sub.invoke({"request": state["request"], "docs": docs, "human_notes": state.get("human_notes", []),
                      "qualification_pages": pages, "precedents": precedents})
    eligibility, is_sw, sw_basis = out["eligibility"], out["is_sw_project"], out["sw_basis"]
    update = {"documents": docs, "eligibility": eligibility.model_dump(mode="json"),
              "is_sw_project": is_sw, "sw_basis": sw_basis}
    if selected_status:
        update["retrieval_status"] = {**retrieval, "r1_qualification": selected_status}
    return update


def _rfp_analysis(state: WorkflowState, deps: FlowDeps | None = None, sub=None) -> dict:
    update = {"workflow_step": "rfp_analysis", "status": "RUNNING"}
    if deps is None:
        return update
    # R2 후보 검색 다음에 매칭·적합도 노드를 연결한다.
    deps.progress(Stage.RFP_ANALYSIS, STAGE_MESSAGES[Stage.RFP_ANALYSIS])
    retrieval = state.get("retrieval_status", {})
    rfp_status = retrieval.get("r1_rfp", {})
    rfp_text = state.get("r1_rfp_text") if rfp_status.get("outcome") in {"FOUND", "EMPTY"} else None
    selected_status = dict(rfp_status)
    if selected_status:
        selected_status["fallback"] = "original_documents_text_selected" if rfp_text is None else None
    out = sub.invoke({"request": state["request"], "docs": _documents(state, deps),
                      "human_notes": state.get("human_notes", []), "is_sw_project": state.get("is_sw_project"),
                      "sw_basis": state.get("sw_basis", ""), "rfp_text": rfp_text})
    summary, questions = out["rfp_summary"], out["questions"]
    update.update(rfp_summary=summary, questions=questions)
    if selected_status:
        update["retrieval_status"] = {**retrieval, "r1_rfp": selected_status}
    return update


def _terminal(state: WorkflowState, step: str, status: str, reason_field: str) -> dict:
    update = {"workflow_step": step, "status": status}
    reason = state["eligibility"].get(reason_field)
    if reason:
        update["reason_summary"] = reason
    return update


def _early_exit(state: WorkflowState) -> dict:
    return _terminal(state, "early_exit", "EARLY_EXIT", "early_exit_reason")


def _waiting_human(state: WorkflowState) -> dict:
    # TODO: 기존 담당자 확인 API와 재개 방식을 확인한 뒤 연결한다.
    return _terminal(state, "waiting_human", "WAITING_HUMAN", "waiting_reason")


def build_graph(deps: FlowDeps | None = None, *, reference_path: str | None = None,
                r2_reference_path: str | None = None):
    """deps(runner·문서·지식)를 주면 노드가 기존 Agent를 부른다. 없으면 입력 Eligibility로 분기만 한다."""
    graph = StateGraph(WorkflowState)
    if deps is not None:
        if not reference_path:
            raise ValueError("build_graph(deps)에는 R3 reference_path가 필요합니다")
        graph.add_node("documents", _at_stage(partial(_prepare_documents, deps=deps), Stage.ELIGIBILITY))
        graph.add_node("r1_qualification", _at_stage(_r1_qualification, Stage.ELIGIBILITY))
        graph.add_node("r1_rfp_index", _at_stage(prepare_r1_rfp_index, Stage.RFP_ANALYSIS))
        graph.add_node("r3_precedents", _at_stage(partial(_r3_precedents, reference_path=reference_path), Stage.ELIGIBILITY))
        graph.add_node("r1_rfp", _at_stage(_r1_rfp, Stage.RFP_ANALYSIS))
        graph.add_node("r2_candidates", _at_stage(_r2_candidates, Stage.FITNESS))
        graph.add_node("r2_matching", _at_stage(partial(_r2_matching, deps=deps), Stage.FITNESS))
        graph.add_node("bid_results", _at_stage(partial(_r2_matching, deps=deps), Stage.FITNESS))
        graph.add_node("r2_references", _at_stage(partial(_r2_references, reference_path=r2_reference_path), Stage.FITNESS))
        graph.add_node("fitness", _at_stage(partial(_fitness, deps=deps), Stage.FITNESS, fitness_graph(deps)))
    graph.add_node("eligibility", _eligibility if deps is None else _at_stage(
        partial(_eligibility, deps=deps), Stage.ELIGIBILITY, eligibility_graph(deps)))
    graph.add_node("rfp_analysis", partial(_rfp_analysis, deps=deps) if deps is None else _at_stage(
        partial(_rfp_analysis, deps=deps), Stage.RFP_ANALYSIS, rfp_graph(deps)))
    graph.add_node("early_exit", _at_stage(_early_exit, Stage.ELIGIBILITY))
    graph.add_node("waiting_human", _at_stage(_waiting_human, Stage.ELIGIBILITY))
    if deps is None:
        graph.add_edge(START, "eligibility")
    else:
        graph.add_edge(START, "documents")
        graph.add_conditional_edges("documents", _route_entry, {
            "r1_qualification": "r1_qualification",
            "r1_rfp_index": "r1_rfp_index",
            "r2_candidates": "r2_candidates",
        })
        graph.add_edge("r1_rfp_index", "r1_rfp")
        graph.add_edge("r1_qualification", "r3_precedents")
        graph.add_edge("r3_precedents", "eligibility")
    if deps is None:
        graph.add_conditional_edges("eligibility", route_eligibility, {route: route for route in ROUTES.values()})
    else:
        graph.add_conditional_edges("eligibility", route_eligibility, {
            "rfp_analysis": "r1_rfp", "early_exit": "early_exit", "waiting_human": "waiting_human"})
        graph.add_edge("r1_rfp", "rfp_analysis")
        graph.add_edge("rfp_analysis", "r2_candidates")
        graph.add_conditional_edges("r2_candidates", _route_r2, ["r2_matching", "bid_results"])
        graph.add_edge("r2_matching", "r2_references")
        graph.add_edge("bid_results", "r2_references")
        graph.add_edge("r2_references", "fitness")
        graph.add_edge("fitness", END)
    for route in ROUTES.values() if deps is None else ("early_exit", "waiting_human"):
        graph.add_edge(route, END)
    return graph.compile()
