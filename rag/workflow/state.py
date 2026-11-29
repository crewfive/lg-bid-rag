"""기존 서비스 응답 스키마와 별개인 내부 그래프 상태."""

from typing import Any, Literal, NotRequired, TypedDict

from agent.sources.documents import ParsedDocument
from contracts.schemas import AnalyzeRequest, Question, RfpSummary


class WorkflowState(TypedDict):
    # build_graph(deps)면 자격 노드가 채운다. deps 없이 부르면 호출자가 검증된 Eligibility를 넣는다.
    eligibility: NotRequired[dict[str, Any]]
    request: NotRequired[AnalyzeRequest]
    human_notes: NotRequired[list[str]]
    documents: NotRequired[list[ParsedDocument]]
    is_sw_project: NotRequired[bool | None]
    sw_basis: NotRequired[str]
    rfp_summary: NotRequired[RfpSummary]
    questions: NotRequired[list[Question]]
    status: NotRequired[Literal["RUNNING", "EARLY_EXIT", "WAITING_HUMAN"]]
    workflow_step: NotRequired[Literal["rfp_analysis", "early_exit", "waiting_human"]]
    reason_summary: NotRequired[str]
