"""LangGraph 종료 State를 기존 결과 조립 입력으로 변환한다."""

from agent.flow.flow import ReviewState
from contracts.schemas import AgentError, Eligibility, Fitness, Question, RfpSummary, Stage, Status

from .state import WorkflowState


def to_review_state(state: WorkflowState) -> ReviewState:
    """AgentService._result()가 받는 ReviewState를 만든다. 오류는 state['error']로 별도 전달한다."""
    request = state["request"]
    documents = state.get("documents", [])
    status = Status(state["status"])
    if status is Status.RUNNING:
        raise ValueError("종료되지 않은 WorkflowState는 결과로 변환할 수 없습니다")
    if status is not Status.FAILED and "documents" not in state:
        raise ValueError("정상 종료 결과에는 documents가 필요합니다")
    stage = Stage(state["stage"])
    eligibility = Eligibility.model_validate(state["eligibility"]) if "eligibility" in state else None
    if status is not Status.FAILED and eligibility is None:
        raise ValueError("정상 종료 결과에는 eligibility가 필요합니다")
    if status is Status.DONE and ("rfp_summary" not in state or "fitness" not in state):
        raise ValueError("DONE 결과에는 rfp_summary와 fitness가 필요합니다")
    if status is Status.FAILED and state.get("error") is None:
        raise ValueError("FAILED 결과에는 AgentError가 필요합니다")
    if state.get("error") is not None:
        AgentError.model_validate(state["error"])
    return ReviewState(
        request=request,
        stage=stage,
        documents=documents,
        eligibility=eligibility,
        human_notes=state.get("human_notes", []),
        is_sw_project=state.get("is_sw_project"),
        sw_basis=state.get("sw_basis", ""),
        rfp_summary=RfpSummary.model_validate(state["rfp_summary"]) if "rfp_summary" in state else None,
        fitness=Fitness.model_validate(state["fitness"]) if "fitness" in state else None,
        questions=[Question.model_validate(q) for q in state.get("questions", [])],
        outcome=status,
        bid_result_queried=state.get("bid_result_queried", False),
    )
