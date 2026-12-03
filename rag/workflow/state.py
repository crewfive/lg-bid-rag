"""기존 서비스 응답 스키마와 별개인 내부 그래프 상태."""

from typing import Any, Literal, NotRequired, TypedDict

from agent.sources.documents import ParsedDocument
from agent.flow.flow import Matching
from contracts.schemas import AgentError, AnalyzeRequest, Fitness, Question, RfpSummary, Stage


class RetrievalStepStatus(TypedDict):
    """검색 한 단계의 결과. attempts는 실제 검색 함수 호출 횟수다."""

    outcome: Literal["NOT_RUN", "FOUND", "EMPTY", "FAILED", "FALLBACK"]
    attempts: int
    error: dict[str, Any] | None
    fallback: str | None
    reason: NotRequired[str]  # 미실행 사유 등 필요한 단계에만 기록


class RetrievalStatus(TypedDict):
    """실행한 검색 단계만 기록한다. 누락된 단계는 미실행으로 취급한다."""

    r1_index: NotRequired[RetrievalStepStatus]
    r1_qualification: NotRequired[RetrievalStepStatus]
    r1_rfp: NotRequired[RetrievalStepStatus]
    r3: NotRequired[RetrievalStepStatus]
    r2_candidates: NotRequired[RetrievalStepStatus]
    r2_suitability_references: NotRequired[RetrievalStepStatus]


class WorkflowState(TypedDict):
    entry_stage: NotRequired[Stage]  # 생략 시 최초 분석(ELIGIBILITY)
    # build_graph(deps)면 자격 노드가 채운다. deps 없이 부르면 호출자가 검증된 Eligibility를 넣는다.
    eligibility: NotRequired[dict[str, Any]]
    request: NotRequired[AnalyzeRequest]
    human_notes: NotRequired[list[str]]
    documents: NotRequired[list[ParsedDocument]]
    is_sw_project: NotRequired[bool | None]
    sw_basis: NotRequired[str]
    rfp_summary: NotRequired[RfpSummary]
    questions: NotRequired[list[Question]]
    status: NotRequired[Literal["RUNNING", "DONE", "EARLY_EXIT", "WAITING_HUMAN", "FAILED"]]
    stage: NotRequired[Stage]
    error: NotRequired[AgentError | None]
    bid_result_queried: NotRequired[bool]
    workflow_step: NotRequired[Literal["rfp_analysis", "r2_matching", "fitness", "early_exit", "waiting_human"]]
    reason_summary: NotRequired[str]
    r1_qualification_pages: NotRequired[list[dict[str, Any]] | None]
    r1_rfp_text: NotRequired[str | None]
    r3_hits: NotRequired[list[dict[str, Any]]]
    r3_condition_status: NotRequired[dict[str, RetrievalStepStatus]]
    r3_query_status: NotRequired[dict[str, list[dict[str, Any]]]]
    r2_query: NotRequired[str]
    r2_candidates: NotRequired[list[dict[str, Any]]]
    r2_matching: NotRequired[Matching]
    r2_suitability_references: NotRequired[list[dict[str, Any]]]
    fitness: NotRequired[Fitness]
    retrieval_status: NotRequired[RetrievalStatus]
