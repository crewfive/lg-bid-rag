"""Eligibility.overall에 따른 그래프 경로 선택."""

from typing import Literal

from .state import WorkflowState

Route = Literal["rfp_analysis", "early_exit", "waiting_human"]
ROUTES: dict[str, Route] = {
    "ELIGIBLE": "rfp_analysis",
    "INELIGIBLE": "early_exit",
    "NEEDS_CHECK": "waiting_human",
}


def route_eligibility(state: WorkflowState) -> Route:
    try:
        overall = state["eligibility"]["overall"]
        return ROUTES[overall]
    except (KeyError, TypeError) as exc:
        raise ValueError("Eligibility.overall must be ELIGIBLE, INELIGIBLE or NEEDS_CHECK") from exc
