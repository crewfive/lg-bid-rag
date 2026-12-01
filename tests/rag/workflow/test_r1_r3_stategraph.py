"""Exercise the R1 to R3 eligibility handoff in a test-only StateGraph."""

from functools import partial

import pytest
from langgraph.graph import END, START, StateGraph

from rag.common import RetrievalError
from rag.workflow.r1_node import search_r1_qualification
from rag.workflow.r3_node import search_r3
from rag.workflow.routing import ROUTES, route_eligibility
from rag.workflow.state import WorkflowState
from tests.fixtures import load_fixture_request


PAGES = [{"file_id": "notice-1", "page": 2, "text": "qualification evidence", "query_ids": ["Q2"]}]
HITS = [{"id": "case-1", "text": "precedent", "score": 0.8,
         "metadata": {"case_ready": False, "reference_status": "unreviewed",
                      "evidence_verified": False}}]


def run_test_graph(*, overall="ELIGIBLE", pages=PAGES, hits=HITS,
                   r1_error=None, r3_error=None, mode="EVALUATION"):
    r1_filters = {"mode": mode, "target_posted_at": 20261129}
    r3_filters = {**r1_filters, **({"target_business_group_id": "BG-1"}
                                 if mode == "EVALUATION" else {})}
    calls = []

    def r1_fake(bid_no, bid_ord, filters, *, docs):
        calls.append(("r1", bid_no, bid_ord, filters))
        if r1_error:
            raise r1_error
        return pages

    def r3_fake(query, filters, *, top_k, reference_path):
        calls.append(("r3", query, filters, top_k, reference_path))
        if r3_error:
            raise r3_error
        return hits

    def eligibility(state):
        calls.append(("eligibility", state["retrieval_status"]["r1_qualification"]["outcome"],
                      state["retrieval_status"]["r3"]["outcome"]))
        return {"eligibility": {"overall": overall}}

    def branch(name):
        def visit(state):
            calls.append(("branch", name))
            return {"workflow_step": name}
        return visit

    graph = StateGraph(WorkflowState)
    graph.add_node("r1", partial(search_r1_qualification, filters=r1_filters, retrieve=r1_fake))
    graph.add_node("r3", partial(search_r3, filters=r3_filters,
                                 reference_path="references.json", retrieve=r3_fake))
    graph.add_node("eligibility", eligibility)
    for name in ROUTES.values():
        graph.add_node(name, branch(name))
        graph.add_edge(name, END)
    graph.add_edge(START, "r1")
    graph.add_edge("r1", "r3")
    graph.add_edge("r3", "eligibility")
    graph.add_conditional_edges("eligibility", route_eligibility,
                                {name: name for name in ROUTES.values()})
    request = load_fixture_request("fx_forecast_reissue")
    result = graph.compile().invoke({"request": request})
    return result, calls, request, r1_filters, r3_filters


@pytest.mark.parametrize("overall,expected", [
    ("ELIGIBLE", "rfp_analysis"),
    ("INELIGIBLE", "early_exit"),
    ("NEEDS_CHECK", "waiting_human"),
])
def test_each_eligibility_route_preserves_retrieval_state(overall, expected):
    result, calls, _, _, _ = run_test_graph(overall=overall)
    assert result["workflow_step"] == expected
    assert result["eligibility"]["overall"] == overall
    assert result["r1_qualification_pages"] == PAGES
    assert result["r3_hits"] == HITS
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"]["outcome"] == "FOUND"
    assert calls[-2:] == [("eligibility", "FOUND", "FOUND"), ("branch", expected)]


@pytest.mark.parametrize("case,expected_r1,expected_r3,expected_r3_calls", [
    ("r1_empty", "EMPTY", "NOT_RUN", 0),
    ("r1_failed", "FALLBACK", "NOT_RUN", 0),
    ("r3_empty", "FOUND", "EMPTY", 1),
    ("r3_failed", "FOUND", "FAILED", 1),
])
def test_empty_and_failed_retrieval_continue_to_eligibility(
    case, expected_r1, expected_r3, expected_r3_calls,
):
    options = {}
    if case == "r1_empty":
        options["pages"] = []
    elif case == "r1_failed":
        options["r1_error"] = RetrievalError("R1", "config_error", "index unavailable")
    elif case == "r3_empty":
        options["hits"] = []
    else:
        options["r3_error"] = RetrievalError("R3", "config_error", "references unavailable")
    result, calls, _, _, _ = run_test_graph(**options)
    assert result["workflow_step"] == "rfp_analysis"
    assert result["r1_qualification_pages"] == (None if case == "r1_failed" else [] if case == "r1_empty" else PAGES)
    assert result["r3_hits"] == []
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == expected_r1
    assert result["retrieval_status"]["r3"]["outcome"] == expected_r3
    assert result["retrieval_status"]["r3"]["attempts"] == expected_r3_calls
    assert sum(call[0] == "r3" for call in calls) == expected_r3_calls
    assert calls[-2:] == [("eligibility", expected_r1, expected_r3),
                          ("branch", "rfp_analysis")]


@pytest.mark.parametrize("mode", ["EVALUATION", "OPERATION"])
def test_mode_filters_reach_each_retriever(mode):
    result, calls, request, r1_filters, r3_filters = run_test_graph(mode=mode)
    assert calls[:2] == [
        ("r1", request.notice.bid_no, request.notice.bid_ord, r1_filters),
        ("r3", "qualification evidence", r3_filters, 5, "references.json"),
    ]
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"]["outcome"] == "FOUND"
