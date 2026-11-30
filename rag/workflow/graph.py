"""자격 확인·제안요청서 분석을 기존 Agent runner로 연결한 StateGraph."""

from functools import partial

from langgraph.graph import END, START, StateGraph

from agent.flow.flow import STAGE_MESSAGES, FlowDeps, analyze_requirements, judge_eligibility
from agent.knowledge.leakage import target_filters
from contracts.schemas import Stage

from .routing import ROUTES, route_eligibility
from .r1_node import search_r1_qualification, search_r1_rfp
from .r3_node import search_r3
from .state import WorkflowState


def _documents(state: WorkflowState, deps: FlowDeps) -> list:
    if "documents" in state:
        return state["documents"]
    return [deps.doc_source.fetch(a) for a in state["request"].attachments]


def _prepare_documents(state: WorkflowState, deps: FlowDeps) -> dict:
    return {"documents": _documents(state, deps)}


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


def _eligibility(state: WorkflowState, deps: FlowDeps | None = None) -> dict:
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
    eligibility, is_sw, sw_basis = judge_eligibility(
        deps, state["request"], docs, state.get("human_notes", []),
        qualification_pages=pages, precedents=precedents,
    )
    update = {"documents": docs, "eligibility": eligibility.model_dump(mode="json"),
              "is_sw_project": is_sw, "sw_basis": sw_basis}
    if selected_status:
        update["retrieval_status"] = {**retrieval, "r1_qualification": selected_status}
    return update


def _rfp_analysis(state: WorkflowState, deps: FlowDeps | None = None) -> dict:
    update = {"workflow_step": "rfp_analysis", "status": "RUNNING"}
    if deps is None:
        return update
    # 적합도 노드가 생기면 그쪽으로 이어진다.
    deps.progress(Stage.RFP_ANALYSIS, STAGE_MESSAGES[Stage.RFP_ANALYSIS])
    retrieval = state.get("retrieval_status", {})
    rfp_status = retrieval.get("r1_rfp", {})
    rfp_text = state.get("r1_rfp_text") if rfp_status.get("outcome") in {"FOUND", "EMPTY"} else None
    selected_status = dict(rfp_status)
    if selected_status:
        selected_status["fallback"] = "original_documents_text_selected" if rfp_text is None else None
    summary, questions = analyze_requirements(
        deps, state["request"], _documents(state, deps), state.get("human_notes", []),
        state.get("is_sw_project"), state.get("sw_basis", ""),
        rfp_text=rfp_text,
    )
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


def build_graph(deps: FlowDeps | None = None, *, reference_path: str | None = None):
    """deps(runner·문서·지식)를 주면 노드가 기존 Agent를 부른다. 없으면 입력 Eligibility로 분기만 한다."""
    graph = StateGraph(WorkflowState)
    if deps is not None:
        if not reference_path:
            raise ValueError("build_graph(deps)에는 R3 reference_path가 필요합니다")
        graph.add_node("documents", partial(_prepare_documents, deps=deps))
        graph.add_node("r1_qualification", _r1_qualification)
        graph.add_node("r3_precedents", partial(_r3_precedents, reference_path=reference_path))
        graph.add_node("r1_rfp", _r1_rfp)
    graph.add_node("eligibility", partial(_eligibility, deps=deps))
    graph.add_node("rfp_analysis", partial(_rfp_analysis, deps=deps))
    graph.add_node("early_exit", _early_exit)
    graph.add_node("waiting_human", _waiting_human)
    if deps is None:
        graph.add_edge(START, "eligibility")
    else:
        graph.add_edge(START, "documents")
        graph.add_edge("documents", "r1_qualification")
        graph.add_edge("r1_qualification", "r3_precedents")
        graph.add_edge("r3_precedents", "eligibility")
    if deps is None:
        graph.add_conditional_edges("eligibility", route_eligibility, {route: route for route in ROUTES.values()})
    else:
        graph.add_conditional_edges("eligibility", route_eligibility, {
            "rfp_analysis": "r1_rfp", "early_exit": "early_exit", "waiting_human": "waiting_human"})
        graph.add_edge("r1_rfp", "rfp_analysis")
    for route in ROUTES.values():
        graph.add_edge(route, END)
    return graph.compile()
