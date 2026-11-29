"""자격 확인·제안요청서 분석을 기존 Agent runner로 연결한 StateGraph."""

from functools import partial

from langgraph.graph import END, START, StateGraph

from agent.flow.flow import STAGE_MESSAGES, FlowDeps, analyze_requirements, judge_eligibility
from contracts.schemas import Stage

from .routing import ROUTES, route_eligibility
from .state import WorkflowState


def _documents(state: WorkflowState, deps: FlowDeps) -> list:
    if "documents" in state:
        return state["documents"]
    return [deps.doc_source.fetch(a) for a in state["request"].attachments]


def _eligibility(state: WorkflowState, deps: FlowDeps | None = None) -> dict:
    if deps is None:  # 호출자가 검증된 Eligibility를 넣은 경우
        route_eligibility(state)
        return {}
    # TODO: R1/R3 검색 결과를 자격 판정 입력으로 연결한다.
    deps.progress(Stage.ELIGIBILITY, STAGE_MESSAGES[Stage.ELIGIBILITY])
    docs = _documents(state, deps)
    eligibility, is_sw, sw_basis = judge_eligibility(deps, state["request"], docs, state.get("human_notes", []))
    return {"documents": docs, "eligibility": eligibility.model_dump(mode="json"), "is_sw_project": is_sw,
            "sw_basis": sw_basis}


def _rfp_analysis(state: WorkflowState, deps: FlowDeps | None = None) -> dict:
    update = {"workflow_step": "rfp_analysis", "status": "RUNNING"}
    if deps is None:
        return update
    # TODO: 필요 시 R1 검색을 연결한다. 적합도 노드가 생기면 그쪽으로 이어진다.
    deps.progress(Stage.RFP_ANALYSIS, STAGE_MESSAGES[Stage.RFP_ANALYSIS])
    summary, questions = analyze_requirements(
        deps, state["request"], _documents(state, deps), state.get("human_notes", []),
        state.get("is_sw_project"), state.get("sw_basis", ""),
    )
    return {**update, "rfp_summary": summary, "questions": questions}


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


def build_graph(deps: FlowDeps | None = None):
    """deps(runner·문서·지식)를 주면 노드가 기존 Agent를 부른다. 없으면 입력 Eligibility로 분기만 한다."""
    graph = StateGraph(WorkflowState)
    graph.add_node("eligibility", partial(_eligibility, deps=deps))
    graph.add_node("rfp_analysis", partial(_rfp_analysis, deps=deps))
    graph.add_node("early_exit", _early_exit)
    graph.add_node("waiting_human", _waiting_human)
    graph.add_edge(START, "eligibility")
    graph.add_conditional_edges("eligibility", route_eligibility, {route: route for route in ROUTES.values()})
    for route in ROUTES.values():
        graph.add_edge(route, END)
    return graph.compile()
