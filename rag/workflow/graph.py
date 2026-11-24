"""자격 결과 분기만 연결한 StateGraph 뼈대."""

from langgraph.graph import END, START, StateGraph

from .routing import ROUTES, route_eligibility
from .state import WorkflowState


def _eligibility(state: WorkflowState) -> dict:
    # TODO: R1/R3 검색과 CrewAI 자격 판정·검증 호출을 연결한다.
    # 현재는 호출자가 검증된 Eligibility를 입력한다.
    route_eligibility(state)
    return {}


def _rfp_analysis(state: WorkflowState) -> dict:
    # TODO: 기존 RFP Agent 및 필요 시 R1 검색을 연결한다.
    # 이 노드는 분석을 수행하지 않으며 다음 연동 경계만 기록한다.
    return {"workflow_step": "rfp_analysis", "status": "RUNNING"}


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


def build_graph():
    graph = StateGraph(WorkflowState)
    graph.add_node("eligibility", _eligibility)
    graph.add_node("rfp_analysis", _rfp_analysis)
    graph.add_node("early_exit", _early_exit)
    graph.add_node("waiting_human", _waiting_human)
    graph.add_edge(START, "eligibility")
    graph.add_conditional_edges("eligibility", route_eligibility, {route: route for route in ROUTES.values()})
    for route in ROUTES.values():
        graph.add_edge(route, END)
    return graph.compile()
