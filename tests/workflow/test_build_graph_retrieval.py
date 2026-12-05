"""Mock 기반 실제 그래프 연결 검사."""

from types import SimpleNamespace

import pytest

from contracts.schemas import AttachmentKind, Budget, Domain, Eligibility, RfpSummary, TextItem
from rag.common import RetrievalError
from workflow import build_graph
from tests.fixtures import load_fixture_request


def run(monkeypatch, *, pages=None, hits=None, index_error=None, r1_error=None,
        r3_error=None, rfp_text="RFP 조항", rfp_error=None,
        overall="ELIGIBLE", supplied=False, prior_status=None, r2_candidates=None, r2_error=None,
        entry=None, fitness_calls=None, scope="도시 데이터 플랫폼 구축", org=None,
        visited=None):
    calls = []
    request = load_fixture_request("fx_forecast_reissue")
    if org:
        request.notice = request.notice.model_copy(update={"org": org})
    docs = [SimpleNamespace(kind=AttachmentKind.NOTICE_DOC)]
    filters = {"mode": request.mode.value, "target_posted_at": 20261129,
               "target_business_group_id": "BG-1"}
    monkeypatch.setattr("workflow.graph.target_filters", lambda **kw: calls.append(("filters", kw)) or filters)

    class Source:
        def fetch(self, attachment):
            calls.append(("fetch", attachment.file_id))
            return docs[0]

    def index(bid_no, bid_ord, passed):
        calls.append(("index", bid_no, bid_ord, passed))
        if index_error:
            raise index_error
        return {}

    def r1(bid_no, bid_ord, passed, *, docs):
        calls.append(("r1", bid_no, bid_ord, passed, docs))
        if isinstance(r1_error, list) and r1_error:
            raise r1_error.pop(0)
        if r1_error and not isinstance(r1_error, list):
            raise r1_error
        return [{"text": "자격", "query_ids": ["Q2"]}] if pages is None else pages

    def r3(query, passed, *, top_k, reference_path):
        calls.append(("r3", query, passed, top_k, reference_path))
        if r3_error:
            raise r3_error
        return [{"id": "case"}] if hits is None else hits

    def rfp(bid_no, bid_ord, passed, *, docs):
        calls.append(("rfp", bid_no, bid_ord, passed, docs))
        if isinstance(rfp_error, list) and rfp_error:
            raise rfp_error.pop(0)
        if rfp_error and not isinstance(rfp_error, list):
            raise rfp_error
        return rfp_text

    monkeypatch.setattr("rag.r1.index_notice", index)
    monkeypatch.setattr("rag.r1.qualification_evidence", r1)
    monkeypatch.setattr("rag.r3.retrieve_for_agent", r3)
    monkeypatch.setattr("rag.r1.rfp_context", rfp)

    def r2(query, passed, *, top_k, agency):
        calls.append(("r2", query, passed, top_k, agency))
        if isinstance(r2_error, list) and r2_error:
            raise r2_error.pop(0)
        if r2_error and not isinstance(r2_error, list):
            raise r2_error
        return [{"id": "candidate-1"}] if r2_candidates is None else r2_candidates

    monkeypatch.setattr("rag.r2.retrieve_candidates", r2)

    # 자격·RFP·적합도 서브그래프는 build_graph가 만들 때 가짜로 바꾼다 (노드가 넘기는 입력만 본다)
    def judge(inp):
        calls.append(("judge", inp["docs"], inp["qualification_pages"], inp["precedents"]))
        return {"eligibility": SimpleNamespace(model_dump=lambda **_: {"overall": overall}),
                "is_sw_project": True, "sw_basis": ""}

    monkeypatch.setattr("workflow.graph.eligibility_graph", lambda _deps: SimpleNamespace(invoke=judge))
    def analyze(inp):
        calls.append(("analyze", inp["docs"], inp["rfp_text"]))
        absent = TextItem(text="기재 없음")
        return {"rfp_summary": RfpSummary(scope=TextItem(text=scope), period=absent,
                                          budget=Budget(), staffing=absent, track_record=absent,
                                          evaluation=absent, cautions=absent, domains=[Domain.AI_INTELLIGENT]),
                "questions": []}

    monkeypatch.setattr("workflow.graph.rfp_graph", lambda _deps: SimpleNamespace(invoke=analyze))
    def match(_deps, _request, _summary, *, candidates):
        calls.append(("match", candidates))
        return SimpleNamespace(draft=SimpleNamespace(similar=[]), results=[],
                               selected_ids=[], candidate_ids=[])

    monkeypatch.setattr("workflow.graph.match_candidates", match)
    def review(inp):
        if fitness_calls is not None:
            fitness_calls.append(inp)
        return {"fitness": SimpleNamespace(opinion="HIGH"), "questions": []}

    monkeypatch.setattr("workflow.graph.fitness_graph", lambda _deps: SimpleNamespace(invoke=review))
    initial = {"request": request}
    if entry:
        initial.update(entry)
    if prior_status is not None:
        initial["retrieval_status"] = prior_status
    if supplied:
        initial["documents"] = docs
    deps = SimpleNamespace(doc_source=Source(), progress=lambda *_: None)
    graph = build_graph(deps, reference_path="reference-from-caller.json")
    if visited is None:
        result = graph.invoke(initial)
    else:
        for mode, chunk in graph.stream(initial, stream_mode=["updates", "values"]):
            if mode == "updates":
                visited.extend(chunk)
            else:
                result = chunk
    return result, calls, request, docs, filters


def test_order_and_state(monkeypatch):
    result, calls, request, _, filters = run(monkeypatch)
    names = [x[0] for x in calls]
    assert names == ["fetch"] * len(request.attachments) + ["filters", "index", "r1", "filters", "r3", "judge", "filters", "rfp", "analyze", "filters", "r2", "match"]
    assert calls[names.index("index")][1:] == (request.notice.bid_no, request.notice.bid_ord, result["documents"])
    assert calls[names.index("r1")][1:] == (request.notice.bid_no, request.notice.bid_ord, filters,
                                             result["documents"])
    assert calls[names.index("r3")][1:] == ("자격", filters, 5, "reference-from-caller.json")
    assert calls[names.index("judge")][1] == result["documents"]
    assert [x[1] for x in calls if x[0] == "filters"] == [
        {"mode": request.mode, "bid_no": request.notice.bid_no,
         "posted_at": request.notice.posted_at}] * 4
    assert result["retrieval_status"]["r1_index"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r3"]["outcome"] == "FOUND"
    assert result["r1_qualification_pages"] == [{"text": "자격", "query_ids": ["Q2"]}]
    assert result["r3_hits"] == [{"id": "case"}]
    assert calls[names.index("rfp")][1:] == (request.notice.bid_no, request.notice.bid_ord,
                                              filters, result["documents"])
    assert calls[names.index("analyze")][1:] == (result["documents"], "RFP 조항")
    assert result["retrieval_status"]["r1_rfp"]["outcome"] == "FOUND"
    assert calls[-2] == ("r2", result["r2_query"], filters, 5, request.notice.demand_org)
    assert calls[-1] == ("match", result["r2_candidates"])
    assert result["workflow_step"] == "fitness"
    assert result["r2_query"] == "도시 데이터 플랫폼 구축"
    assert result["retrieval_status"]["r2_candidates"]["outcome"] == "FOUND"


@pytest.mark.parametrize("outcome", ["FOUND", "EMPTY", "FAILED", "NOT_RUN"])
def test_r2_outcome_visits_correct_node_and_continues_to_fitness(monkeypatch, outcome):
    visited, fitness_calls = [], []
    kwargs = {"scope": "기재 없음"} if outcome == "NOT_RUN" else {
        "r2_candidates": [{"id": "candidate-1"}] if outcome == "FOUND" else [],
        "r2_error": RetrievalError("R2", "config_error", "unavailable") if outcome == "FAILED" else None,
    }
    result, calls, *_ = run(monkeypatch, visited=visited, fitness_calls=fitness_calls, **kwargs)

    selected = "r2_matching" if outcome == "FOUND" else "bid_results"
    skipped = "bid_results" if outcome == "FOUND" else "r2_matching"
    assert visited.index("r2_candidates") < visited.index(selected) < visited.index("r2_references") < visited.index("fitness")
    assert skipped not in visited
    assert result["retrieval_status"]["r2_candidates"]["outcome"] == outcome
    assert result["status"] == "DONE" and result["workflow_step"] == "fitness"
    assert result["bid_result_queried"] is True
    assert len(fitness_calls) == 1 and len([call for call in calls if call[0] == "match"]) == 1


@pytest.mark.parametrize("stage", ["ELIGIBILITY", "RFP_ANALYSIS", "FITNESS"])
def test_scope_only_r2_query_in_each_entry_path(monkeypatch, stage):
    absent = TextItem(text="기재 없음")
    entry = {"entry_stage": stage}
    if stage != "ELIGIBILITY":
        entry["eligibility"] = {"overall": "ELIGIBLE"}
    if stage == "FITNESS":
        entry["rfp_summary"] = RfpSummary(
            scope=TextItem(text="도시 데이터 플랫폼 구축"), period=absent,
            budget=Budget(), staffing=absent, track_record=absent,
            evaluation=absent, cautions=absent, domains=[Domain.AI_INTELLIGENT])

    result, calls, request, _, filters = run(monkeypatch, entry=entry)

    assert result["r2_query"] == "도시 데이터 플랫폼 구축"
    assert ("r2", "도시 데이터 플랫폼 구축", filters, 5, request.notice.demand_org) in calls
    assert request.notice.name not in result["r2_query"]
    assert Domain.AI_INTELLIGENT.value not in result["r2_query"]


@pytest.mark.parametrize("stage", ["ELIGIBILITY", "RFP_ANALYSIS", "FITNESS"])
@pytest.mark.parametrize("missing_scope", ["기재 없음", "  \n  "])
def test_missing_task_scope_skips_both_search_routes_but_continues_fitness(
    monkeypatch, stage, missing_scope,
):
    absent = TextItem(text="기재 없음")
    entry = {"entry_stage": stage}
    if stage != "ELIGIBILITY":
        entry["eligibility"] = {"overall": "ELIGIBLE"}
    if stage == "FITNESS":
        entry["rfp_summary"] = RfpSummary(
            scope=TextItem(text=missing_scope), period=absent, budget=Budget(),
            staffing=absent, track_record=absent, evaluation=absent, cautions=absent)
    fitness_calls = []
    result, calls, *_ = run(
        monkeypatch, entry=entry, scope=missing_scope, fitness_calls=fitness_calls)

    names = [call[0] for call in calls]
    assert "r2" not in names  # retrieve_candidates가 의미·동일 기관 검색을 함께 수행한다.
    assert ("match", []) in calls
    assert result["r2_query"] == "" and result["r2_candidates"] == []
    assert result["retrieval_status"]["r2_candidates"] == {
        "outcome": "NOT_RUN", "attempts": 0, "error": None,
        "fallback": None, "reason": "no_usable_task_scope"}
    assert result["r2_matching"].selected_ids == []
    assert result["bid_result_queried"] is True
    assert result["status"] == "DONE" and result["workflow_step"] == "fitness"
    assert len(fitness_calls) == 1



def test_r2_agency_is_demand_org_for_delegated_notice(monkeypatch):
    _, calls, request, _, _ = run(monkeypatch, org="조달청 서울지방조달청")

    assert request.notice.org == "조달청 서울지방조달청"
    assert [c[4] for c in calls if c[0] == "r2"] == ["기상청"]

def test_rfp_entry_indexes_without_eligibility_search(monkeypatch):
    result, calls, request, _, _ = run(monkeypatch, entry={
        "entry_stage": "RFP_ANALYSIS", "eligibility": {"overall": "ELIGIBLE"}})
    names = [call[0] for call in calls]
    assert names == ["fetch"] * len(request.attachments) + [
        "index", "filters", "rfp", "analyze", "filters", "r2", "match"]
    assert result["retrieval_status"]["r1_index"]["outcome"] == "FOUND"
    assert result["retrieval_status"]["r1_rfp"]["outcome"] == "FOUND"
    assert result["status"] == "DONE"


def test_rfp_entry_index_failure_uses_original_documents(monkeypatch):
    error = RetrievalError("R1", "timeout", "index unavailable")
    result, calls, *_ = run(monkeypatch, index_error=error, entry={
        "entry_stage": "RFP_ANALYSIS", "eligibility": {"overall": "ELIGIBLE"}})
    names = [call[0] for call in calls]
    assert names.count("index") == 2
    assert "rfp" not in names and "analyze" in names
    assert result["retrieval_status"]["r1_index"]["outcome"] == "FAILED"
    assert result["retrieval_status"]["r1_rfp"]["outcome"] == "FALLBACK"


def test_fitness_entry_skips_eligibility_and_rfp(monkeypatch):
    absent = TextItem(text="기재 없음")
    summary = RfpSummary(scope=TextItem(text="도시 데이터 플랫폼 구축"), period=absent,
                         budget=Budget(), staffing=absent, track_record=absent,
                         evaluation=absent, cautions=absent)
    result, calls, request, *_ = run(monkeypatch, entry={
        "entry_stage": "FITNESS", "eligibility": {"overall": "ELIGIBLE"},
        "rfp_summary": summary})
    names = [call[0] for call in calls]
    assert names == ["fetch"] * len(request.attachments) + ["filters", "r2", "match"]
    assert result["rfp_summary"] == summary and result["status"] == "DONE"


@pytest.mark.parametrize("stage,expected_tail", [
    ("RFP_ANALYSIS", ["index", "filters", "rfp", "analyze", "filters", "r2", "match"]),
    ("FITNESS", ["filters", "r2", "match"]),
])
def test_unconfirmed_eligibility_enters_later_stage(monkeypatch, stage, expected_tail):
    eligibility = Eligibility(overall="NEEDS_CHECK", unconfirmed=True)
    entry = {"entry_stage": stage, "eligibility": eligibility.model_dump(mode="json")}
    if stage == "FITNESS":
        absent = TextItem(text="기재 없음")
        entry["rfp_summary"] = RfpSummary(
            scope=TextItem(text="도시 데이터 플랫폼 구축"), period=absent, budget=Budget(),
            staffing=absent, track_record=absent, evaluation=absent, cautions=absent)

    result, calls, request, *_ = run(monkeypatch, entry=entry)

    assert [call[0] for call in calls] == ["fetch"] * len(request.attachments) + expected_tail
    assert result["eligibility"]["overall"] == "NEEDS_CHECK"
    assert result["eligibility"]["unconfirmed"] is True
    assert result["status"] == "DONE"


def test_fitness_entry_passes_reused_sections_and_new_documents(monkeypatch):
    eligibility = Eligibility(overall="ELIGIBLE")
    absent = TextItem(text="기재 없음")
    summary = RfpSummary(scope=TextItem(text="기존 RFP 범위"), period=absent,
                         budget=Budget(), staffing=absent, track_record=absent,
                         evaluation=absent, cautions=absent)
    notes = ["담당자 자격 확인: 검토 완료", "재분석 요청 사유: 경쟁사 확인"]
    fitness_calls = []
    result, calls, request, docs, _ = run(monkeypatch, entry={
        "entry_stage": "FITNESS", "eligibility": eligibility.model_dump(mode="json"),
        "rfp_summary": summary, "is_sw_project": False, "sw_basis": "기존 SW 판단",
        "human_notes": notes}, fitness_calls=fitness_calls)

    assert [call[0] for call in calls] == ["fetch"] * len(request.attachments) + ["filters", "r2", "match"]
    assert len(fitness_calls) == 1
    passed = fitness_calls[0]
    assert passed["request"] == request
    assert passed["docs"] == result["documents"] == [docs[0]] * len(request.attachments)
    assert passed["eligibility"] == eligibility
    assert passed["rfp_summary"] == summary
    assert (passed["is_sw_project"], passed["sw_basis"], passed["human_notes"]) == (False, "기존 SW 판단", notes)
    assert passed["matching"] == result["r2_matching"]
    assert passed["suitability_refs"] is None


@pytest.mark.parametrize("entry", [
    {"entry_stage": "UNKNOWN"},
    {"entry_stage": "RFP_ANALYSIS"},
    {"entry_stage": "RFP_ANALYSIS", "eligibility": {"overall": "NEEDS_CHECK"}},
    {"entry_stage": "FITNESS", "eligibility": {"overall": "ELIGIBLE"}},
    {"entry_stage": "FITNESS", "eligibility": {"overall": "ELIGIBLE"}, "rfp_summary": {}},
])
def test_later_entry_requires_valid_previous_sections(monkeypatch, entry):
    with pytest.raises(ValueError):
        run(monkeypatch, entry=entry)


@pytest.mark.parametrize("case,candidates,error,outcome,attempts", [
    ("found", [{"id": "candidate-1"}], None, "FOUND", 1),
    ("empty", [], None, "EMPTY", 1),
    ("failed", None, RetrievalError("R2", "config_error", "unavailable"), "FAILED", 1),
    ("retry_failed", None, RetrievalError("R2", "timeout", "unavailable"), "FAILED", 2),
    ("retry_success", [{"id": "candidate-1"}], [RetrievalError("R2", "timeout", "temporary")], "FOUND", 2),
])
def test_r2_search_outcomes_in_graph(monkeypatch, case, candidates, error, outcome, attempts):
    result, calls, request, _, filters = run(
        monkeypatch, r2_candidates=candidates, r2_error=error)
    assert result["retrieval_status"]["r2_candidates"]["outcome"] == outcome
    assert result["retrieval_status"]["r2_candidates"]["attempts"] == attempts
    assert len([call for call in calls if call[0] == "r2"]) == attempts
    assert result["r2_candidates"] == ([] if outcome in {"EMPTY", "FAILED"} else candidates)
    assert next(call for call in calls if call[0] == "match")[1] == result["r2_candidates"]
    assert result["r2_query"] == "도시 데이터 플랫폼 구축"
    assert all(call[2:] == (filters, 5, request.notice.org) for call in calls if call[0] == "r2")
    if outcome == "FAILED":
        assert result["retrieval_status"]["r2_candidates"]["error"] == error.to_state()


@pytest.mark.parametrize("overall", ["INELIGIBLE", "NEEDS_CHECK"])
def test_noneligible_branches_do_not_search_r2(monkeypatch, overall):
    result, calls, *_ = run(monkeypatch, overall=overall)
    assert "r2" not in [call[0] for call in calls]
    assert "r2_candidates" not in result
    assert result["workflow_step"] == ("early_exit" if overall == "INELIGIBLE" else "waiting_human")


def test_preloaded_documents_not_fetched_twice(monkeypatch):
    result, calls, _, docs, _ = run(monkeypatch, supplied=True)
    assert not any(x[0] == "fetch" for x in calls)
    assert result["documents"] == docs


def test_old_retrieval_status_is_replaced_when_steps_rerun(monkeypatch):
    old = {"r1_qualification": {"outcome": "FAILED", "attempts": 2, "error": {}, "fallback": None},
           "r3": {"outcome": "FAILED", "attempts": 2, "error": {}, "fallback": None},
           "r2_candidates": {"outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}
    result, _, _, _, _ = run(monkeypatch, prior_status=old)
    status = result["retrieval_status"]
    assert status["r1_qualification"]["outcome"] == "FOUND"
    assert status["r3"]["outcome"] == "FOUND"
    assert status["r2_candidates"]["outcome"] == "FOUND"
    assert old["r2_candidates"]["outcome"] == "EMPTY"
    assert old["r1_qualification"]["outcome"] == "FAILED"


@pytest.mark.parametrize("case,r1_status,r3_status,pages_arg,hits_arg,reason", [
    ("r1_empty", "EMPTY", "NOT_RUN", [], [], "r1_qualification_empty"),
    ("r1_failed", "FALLBACK", "NOT_RUN", None, [], "r1_qualification_failed"),
    ("index_failed", "FALLBACK", "NOT_RUN", None, [], "r1_index_failed"),
    ("r3_empty", "FOUND", "EMPTY", [{"text": "자격", "query_ids": ["Q2"]}], [], None),
    ("r3_failed", "FOUND", "FAILED", [{"text": "자격", "query_ids": ["Q2"]}], [], None),
])
def test_agent_delivery(monkeypatch, case, r1_status, r3_status, pages_arg, hits_arg, reason):
    kw = {}
    if case == "r1_empty":
        kw["pages"] = []
    elif case == "r1_failed":
        kw["r1_error"] = RetrievalError("R1", "config_error", "search failed")
    elif case == "index_failed":
        kw["index_error"] = RetrievalError("R1", "config_error", "index failed")
    elif case == "r3_empty":
        kw["hits"] = []
    else:
        kw["r3_error"] = RetrievalError("R3", "config_error", "search failed")
    result, calls, _, _, _ = run(monkeypatch, **kw)
    assert result["retrieval_status"]["r1_qualification"]["outcome"] == r1_status
    assert result["retrieval_status"]["r3"]["outcome"] == r3_status
    if reason is not None:
        assert result["retrieval_status"]["r3"]["reason"] == reason
    else:
        assert "reason" not in result["retrieval_status"]["r3"]
    judge = next(x for x in calls if x[0] == "judge")
    assert judge[2:] == (pages_arg, hits_arg)
    if case in {"r1_empty", "r1_failed", "index_failed"}:
        assert not any(x[0] == "r3" for x in calls)
    if case == "index_failed":
        assert not any(x[0] == "r1" for x in calls)


@pytest.mark.parametrize("overall,step", [
    ("ELIGIBLE", "fitness"), ("INELIGIBLE", "early_exit"),
    ("NEEDS_CHECK", "waiting_human"),
])
def test_existing_branch(monkeypatch, overall, step):
    result, calls, _, _, _ = run(monkeypatch, overall=overall)
    assert result["workflow_step"] == step
    if overall != "ELIGIBLE":
        assert not any(call[0] in {"rfp", "analyze"} for call in calls)
        assert "r1_rfp" not in result["retrieval_status"]


@pytest.mark.parametrize("case,outcome,attempts,agent_text,fallback", [
    ("found", "FOUND", 1, "RFP 조항", None),
    ("empty", "EMPTY", 1, "", None),
    ("retry", "FOUND", 2, "RFP 조항", None),
    ("failed", "FALLBACK", 1, None, "original_documents_text_selected"),
    ("retry_failed", "FALLBACK", 2, None, "original_documents_text_selected"),
])
def test_rfp_agent_delivery_and_fallback(monkeypatch, case, outcome, attempts, agent_text, fallback):
    kw = {}
    if case == "empty":
        kw["rfp_text"] = ""
    elif case == "retry":
        kw["rfp_error"] = [RetrievalError("R1", "timeout", "temporary")]
    elif case == "failed":
        kw["rfp_error"] = RetrievalError("R1", "config_error", "unavailable")
    elif case == "retry_failed":
        kw["rfp_error"] = RetrievalError("R1", "rate_limit", "unavailable")
    result, calls, _, _, _ = run(monkeypatch, **kw)
    status = result["retrieval_status"]["r1_rfp"]
    assert (status["outcome"], status["attempts"], status["fallback"]) == (outcome, attempts, fallback)
    assert result["r1_rfp_text"] == agent_text
    assert next(call for call in calls if call[0] == "analyze") == (
        "analyze", result["documents"], agent_text)
    assert len([call for call in calls if call[0] == "rfp"]) == attempts
    assert result["retrieval_status"]["r1_index"]["fallback"] is None


def test_rfp_and_r2_previous_state_is_replaced(monkeypatch):
    previous = {"r1_rfp": {"outcome": "FAILED", "attempts": 2, "error": {},
                           "fallback": "original_documents_text_selected"},
                "r2_candidates": {"outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}
    result, _, _, _, _ = run(monkeypatch, prior_status=previous)
    assert result["retrieval_status"]["r1_rfp"] == {
        "outcome": "FOUND", "attempts": 1, "error": None, "fallback": None}
    assert result["retrieval_status"]["r2_candidates"]["outcome"] == "FOUND"
    assert previous["r2_candidates"]["outcome"] == "EMPTY"
    assert previous["r1_rfp"]["fallback"] == "original_documents_text_selected"


def test_reference_path_required_for_deps():
    with pytest.raises(ValueError, match="reference_path"):
        build_graph(SimpleNamespace())


@pytest.mark.parametrize("case,expected_fallback", [
    ("found", None), ("empty", None), ("retried", None),
    ("search_failed", "original_qualification_pages_selected"),
    ("index_failed", "original_qualification_pages_selected"),
])
def test_r1_fallback_selection_and_agent_value(monkeypatch, case, expected_fallback):
    kw = {}
    if case == "empty":
        kw["pages"] = []
    elif case == "retried":
        kw["r1_error"] = [RetrievalError("R1", "timeout", "temporary")]
    elif case == "search_failed":
        kw["r1_error"] = RetrievalError("R1", "config_error", "search failed")
    elif case == "index_failed":
        kw["index_error"] = RetrievalError("R1", "config_error", "index failed")
    result, calls, _, _, _ = run(monkeypatch, **kw)
    r1 = result["retrieval_status"]["r1_qualification"]
    assert r1["fallback"] == expected_fallback
    judge = next(x for x in calls if x[0] == "judge")
    assert (judge[2] is None) == (expected_fallback is not None)
    if case == "retried":
        assert r1["outcome"] == "FOUND" and r1["attempts"] == 2
    if case == "index_failed":
        assert result["retrieval_status"]["r1_index"]["fallback"] is None
        assert r1["outcome"] == "FALLBACK"
    if case == "search_failed":
        assert r1["outcome"] == "FALLBACK"


def test_fallback_selection_and_r2_rerun_replace_old_values(monkeypatch):
    prior = {"r1_qualification": {"outcome": "FAILED", "attempts": 1, "error": {},
                                  "fallback": "original_qualification_pages_selected"},
             "r2_candidates": {"outcome": "EMPTY", "attempts": 1, "error": None, "fallback": None}}
    result, _, _, _, _ = run(monkeypatch, prior_status=prior)
    status = result["retrieval_status"]
    assert status["r1_qualification"]["outcome"] == "FOUND"
    assert status["r1_qualification"]["fallback"] is None
    assert status["r2_candidates"]["outcome"] == "FOUND"
    assert prior["r2_candidates"]["outcome"] == "EMPTY"
    assert prior["r1_qualification"]["fallback"] == "original_qualification_pages_selected"


def test_no_core_documents_records_selection_without_running_agent_search(monkeypatch):
    request = load_fixture_request("fx_forecast_reissue")
    error = RetrievalError("R1", "config_error", "index failed")
    monkeypatch.setattr("rag.r1.index_notice", lambda *_: (_ for _ in ()).throw(error))
    monkeypatch.setattr("rag.r3.retrieve_for_agent", lambda *_a, **_kw: pytest.fail("R3 must not run"))
    monkeypatch.setattr("workflow.graph.target_filters", lambda **_kw: {
        "mode": "EVALUATION", "target_posted_at": 20261129, "target_business_group_id": "BG-1"})
    monkeypatch.setattr("agent.agents.eligibility.agent.find_qualification_pages",
                        lambda *_: pytest.fail("original search must not run"))
    deps = SimpleNamespace(progress=lambda *_: None)
    result = build_graph(deps, reference_path="unused-in-mock.json").invoke(
        {"request": request, "documents": []})
    assert result["workflow_step"] == "waiting_human"
    assert "보류-3" in result["eligibility"]["waiting_reason"]
    assert result["retrieval_status"]["r1_qualification"]["fallback"] == \
        "original_qualification_pages_selected"
