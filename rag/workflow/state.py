"""기존 서비스 응답 스키마와 별개인 내부 그래프 상태."""

from typing import Any, Literal, NotRequired, TypedDict


class WorkflowState(TypedDict):
    # 검증된 Eligibility를 기존 Agent 어댑터가 전달할 예정.
    eligibility: dict[str, Any]
    status: NotRequired[Literal["RUNNING", "EARLY_EXIT", "WAITING_HUMAN"]]
    workflow_step: NotRequired[Literal["rfp_analysis", "early_exit", "waiting_human"]]
    reason_summary: NotRequired[str]
