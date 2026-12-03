"""Offline contract tests. No embedding API, Chroma database or Agent is used."""
import copy
import importlib
import json

import pytest

from rag import r2, r3
from rag.common import RetrievalError, prepare_leak_metadata
from rag.retrieval_config import sha256

F = {"mode": "EVALUATION", "target_posted_at": 20260101,
     "target_business_group_id": "TARGET"}


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def document(identifier, source="R2", date=20250101, group="BG1", agency="Agency A", ordinal="000"):
    return {"id": identifier, "text": "공고명: Example\n[조건] 예외: 예\n자격 근거: Reviewed source clause",
            "metadata": dict(prepare_leak_metadata(date, date, group), source=source,
                             bid_no=identifier, bid_ord=ordinal, agency=agency,
                             source_file="notice.pdf", evidence_location="page 2",
                             source_workbook="cases.xlsx", source_sheet="cases", source_row=2,
                             content_type="summary", evidence_verified=False),
            "reference": {"past_judgment": "가능", "past_signal": "가능-1, 가능-2"}}


def approved(doc):
    m = doc["metadata"]
    src = {"file": "review.xlsx", "sheet": "review", "row": 2}
    return {"id": doc["id"], "bid_no": m["bid_no"], "bid_ord": m["bid_ord"],
            "review_status": "approved", "review_note": "Checked against the original",
            "known_at": 20250102, "known_at_basis": "Historical source publication checked",
            "summary": "Reviewed summary", "judgment": "가능", "reason": "Reviewed reason",
            "signals": ["가능-1"], "scope_limitations": ["Only for the stated exception"],
            "source": src,
            "fields": [{"name": "분야: AI", "value": "Y", "reason": "AI task documented",
                        "source": src, "evidence_source": {"file": "notice.pdf", "location": "page 2"}}]}


@pytest.fixture
def active(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_DATA_ROOT", str(tmp_path))
    docs = {"R2": [document("A"), document("B", date=20250201),
                   document("OTHER", agency="Agency B"), document("FUTURE", date=20270101),
                   document("SELF", group="TARGET"), document("UNDATED", date=None)],
            "R3": [document("CASE", source="R3"), document("CASE_SELF", source="R3", group="TARGET")]}
    entries, stores = {}, {}
    for source in docs:
        dp, mp = tmp_path / (source + "_docs.json"), tmp_path / (source + "_manifest.json")
        write(dp, docs[source]); write(mp, {"collection_name": source.lower()})
        entries[source] = {"method": "vector" if source == "R2" else "hybrid", "top_k": 5, "pool_size": 20,
                           "documents": dp.name, "documents_sha256": sha256(dp),
                           "manifest": mp.name, "manifest_sha256": sha256(mp), "evaluation": "eval"}
        store = {"schema_version": 1, "source": source, "documents_sha256": sha256(dp),
                 "records": [approved(d) for d in docs[source]]}
        rp = tmp_path / (source + "_references.json")
        write(rp, store); stores[source] = (rp, store)
    cfg = tmp_path / "processed/r2_r3_active.json"
    write(cfg, {"schema_version": 1, "sources": entries})
    return {"root": tmp_path, "docs": docs, "stores": stores, "entries": entries, "config": cfg}


def search_result(doc, score=0.5):
    return {"id": doc["id"], "text": doc["text"], "score": score,
            "metadata": dict(doc["metadata"], score_type="negative_distance")}


def field_lookup(active, selected=None, allowed=None):
    return r2.get_suitability_references(selected if selected is not None else ["A"], F,
        reference_path=active["stores"]["R2"][0],
        allowed_candidate_ids=allowed if allowed is not None else ["A", "B"])


def case_lookup(active, items=None, filters=None):
    return r3.attach_case_references(items if items is not None else ["CASE"], filters or F,
                                    reference_path=active["stores"]["R3"][0])


def test_agency_filters_order_limit_and_no_api(active):
    before = copy.deepcopy(active["docs"])
    candidates = r2.search_same_agency(" Agency A ", F)
    assert [c["id"] for c in candidates] == ["B", "A"]
    assert all(c["semantic_score"] is None for c in candidates)
    assert r2.search_same_agency("Agency A", F, limit=1)[0]["id"] == "B"
    assert r2.search_same_agency("Unknown", F) == []
    assert active["docs"] == before


def test_operation_preserves_missing_date_flag(active):
    result = r2.search_same_agency("Agency A", dict(F, mode="OPERATION"), limit=20)
    by_id = {r["id"]: r for r in result}
    assert "SELF" in by_id and "FUTURE" not in by_id
    assert by_id["UNDATED"]["metadata"]["date_unverified"] is True


@pytest.mark.parametrize("agency,limit", [("", 5), (None, 5), ("Agency A", 0), ("Agency A", True)])
def test_invalid_agency_inputs(active, agency, limit):
    with pytest.raises(RetrievalError) as error:
        r2.search_same_agency(agency, F, limit)
    assert error.value.reason == "invalid_filter" and not error.value.retryable


def test_merge_deduplicates_routes_without_resorting(active):
    search = [search_result(active["docs"]["R2"][0]), search_result(active["docs"]["R2"][2])]
    agency = r2.search_same_agency("Agency A", F)
    original = copy.deepcopy((search, agency))
    merged = r2.merge_candidate_pools(search, agency, F)
    assert [x["id"] for x in merged] == ["A", "OTHER", "B"]
    assert merged[0]["search_routes"] == ["semantic", "same_agency"]
    assert merged[2]["semantic_score"] is None
    assert (search, agency) == original


@pytest.mark.parametrize("kind", ["future", "text", "score", "stale_agency"])
def test_merge_rejects_invalid_candidates(active, kind):
    item = search_result(active["docs"]["R2"][0]); agency = []
    if kind == "future": item = search_result(active["docs"]["R2"][3])
    if kind == "text": item["text"] = "Different text"
    if kind == "score": item["score"] = float("nan")
    if kind == "stale_agency":
        agency = r2.search_same_agency("Agency A", F); agency[0]["documents_sha256"] = "old"
    with pytest.raises(RetrievalError):
        r2.merge_candidate_pools([item], agency, F)


def test_r2_reference_ready_and_missing_reason(active):
    assert field_lookup(active)[0]["reference_status"] == "ready"
    path, store = active["stores"]["R2"]
    store["records"][0]["fields"][0]["reason"] = None; write(path, store)
    result = field_lookup(active)[0]
    assert result["reference_status"] == "partial"
    assert result["fields"][0]["value"] == "Y"
    assert "reason" in result["fields"][0]["missing_fields"]


def test_matcher_cannot_select_unoffered_candidate(active):
    with pytest.raises(RetrievalError) as error:
        field_lookup(active, ["OTHER"])
    assert error.value.reason == "invalid_filter"


def test_r3_fields_and_unknown_scope_are_distinct(active):
    case = case_lookup(active)[0]
    assert case["reference_status"] == "ready" and case["judgment"] == "가능"
    assert case["evidence_verified"] is False and case["content_type"] == "summary"
    path, store = active["stores"]["R3"]
    store["records"][0]["scope_limitations"] = None; write(path, store)
    assert case_lookup(active)[0]["reference_status"] == "partial"
    store["records"][0]["scope_limitations"] = []; write(path, store)
    assert case_lookup(active)[0]["reference_status"] == "ready"


@pytest.mark.parametrize("source", ["R2", "R3"])
@pytest.mark.parametrize("state,expected", [("pending", "unreviewed"), ("future", "excluded_by_time"),
                                          ("unknown_date", "date_unverified"), ("missing", "missing")])
def test_reference_state_never_leaks_unapproved_values(active, source, state, expected):
    path, store = active["stores"][source]
    if state == "missing": store["records"] = []
    elif state == "pending": store["records"][0]["review_status"] = "pending"
    elif state == "future": store["records"][0]["known_at"] = 20270101
    else: store["records"][0]["known_at"] = None
    write(path, store)
    result = (field_lookup(active) if source == "R2" else case_lookup(active))[0]
    assert result["reference_status"] == expected
    assert result.get("fields", []) == []
    assert result.get("judgment") is None


@pytest.mark.parametrize("kind", ["hash", "ordinal", "duplicate", "earlier_date", "no_basis", "json", "missing_file"])
def test_broken_reference_is_error_not_empty(active, kind):
    path, store = active["stores"]["R3"]
    if kind == "hash": store["documents_sha256"] = "wrong"
    if kind == "ordinal": store["records"][0]["bid_ord"] = "001"
    if kind == "duplicate": store["records"].append(copy.deepcopy(store["records"][0]))
    if kind == "earlier_date": store["records"][0]["known_at"] = 20240101
    if kind == "no_basis": store["records"][0]["known_at_basis"] = ""
    write(path, store)
    if kind == "json": path.write_text("broken", encoding="utf-8")
    if kind == "missing_file": path.unlink()
    with pytest.raises(RetrievalError) as error:
        case_lookup(active)
    assert error.value.reason == "config_error"


def test_no_results_need_no_reference_file(active):
    active["stores"]["R3"][0].unlink()
    assert case_lookup(active, []) == []


def test_cross_filter_case_cannot_be_attached(active):
    with pytest.raises(RetrievalError) as error:
        case_lookup(active, ["CASE_SELF"])
    assert error.value.reason == "invalid_filter"


def test_gold_and_company_assessment_fields_not_forwarded(active):
    path, store = active["stores"]["R3"]
    store["records"][0].update(gold_reason="DO_NOT_FORWARD", company_assessment_note="DO_NOT_FORWARD")
    store["records"][0]["source"]["extra"] = "DO_NOT_FORWARD"
    write(path, store)
    assert "DO_NOT_FORWARD" not in json.dumps(case_lookup(active))


def test_tampered_corpus_rejected(active):
    path = active["root"] / active["entries"]["R2"]["documents"]
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(RetrievalError): r2.search_same_agency("Agency A", F)


def test_duplicate_notice_rejected_even_with_updated_hash(active):
    path = active["root"] / active["entries"]["R2"]["documents"]
    docs = copy.deepcopy(active["docs"]["R2"])
    duplicate = copy.deepcopy(docs[0]); duplicate["id"] = "another_id"; docs.append(duplicate)
    write(path, docs)
    active["entries"]["R2"]["documents_sha256"] = sha256(path)
    write(active["config"], {"schema_version": 1, "sources": active["entries"]})
    with pytest.raises(RetrievalError): r2.search_same_agency("Agency A", F)


def test_r3_template_preserves_active_evidence_and_stays_pending(active):
    module = importlib.import_module("scripts.retrieval.prepare_r3_data")
    store = module.build_reference_template()
    rec = store["records"][0]
    assert rec["reason"] == "Reviewed source clause"
    assert rec["signals"] == ["가능-1", "가능-2"]
    assert rec["scope_limitations"] is None and rec["known_at"] is None
    assert rec["review_status"] == "pending"
    path = active["root"] / "new_draft.json"
    module.write_reference_template(path)
    with pytest.raises(FileExistsError): module.write_reference_template(path)


def test_r2_template_does_not_copy_bid_results(active):
    from openpyxl import Workbook
    module = importlib.import_module("scripts.retrieval.prepare_r2_expanded_data")
    wb = Workbook(); sheet = wb.active; sheet.title = "공고별 결과"
    sheet.append(["공고번호", "사업번호", "LG 응찰"]); sheet.append(["A", 1, "DO_NOT_FORWARD"])
    summary = wb.create_sheet("사업 요약")
    summary.append(["사업번호", "처음 공고번호", "분야: AI", "최종 낙찰자"])
    summary.append([1, "A", "Y", "DO_NOT_FORWARD"])
    path = active["root"] / "criteria.xlsx"; wb.save(path); wb.close()
    result = module.build_reference_template(path)
    rec = result["records"][0]
    assert rec["fields"][0]["value"] == "Y" and rec["fields"][0]["reason"] is None
    assert rec["review_status"] == "pending"
    assert "DO_NOT_FORWARD" not in json.dumps(result)
    assert result["records"][1]["fields"] == []


def test_r2_retrieve_wrapper_keeps_original_contract(monkeypatch):
    captured = {}
    def fake(query, filters, top_k, **kwargs):
        captured.update(query=query, filters=filters, top_k=top_k, **kwargs)
        return [{"id": "kept", "text": "kept", "score": 1.0, "metadata": {}}]
    monkeypatch.setattr(r3, "retrieve", fake)
    result = r2.retrieve("query", F, top_k=20)
    assert captured["_source"] == "R2" and captured["method"] is None
    assert captured["top_k"] == 20 and set(result[0]) == {"id", "text", "score", "metadata"}


def test_r2_single_call_combines_and_preserves_scores(active, monkeypatch):
    hits = [search_result(active["docs"]["R2"][0], 0.75)]
    before = copy.deepcopy(hits)
    calls = []
    def fake(*args, **kwargs):
        calls.append(kwargs)
        return hits
    monkeypatch.setattr(r2, "retrieve", fake)
    result = r2.retrieve_candidates("query", F, agency="Agency A")
    assert len(calls) == 1
    assert [x["id"] for x in result] == ["A", "B"]
    assert result[0]["score"] == 0.75
    assert result[0]["metadata"]["search_routes"] == ["semantic", "same_agency"]
    assert result[1]["score"] is None
    assert all(set(x) == {"id", "text", "score", "metadata"} for x in result)
    assert hits == before


def test_r2_empty_search_keeps_agency_candidates(active, monkeypatch):
    monkeypatch.setattr(r2, "retrieve", lambda *a, **k: [])
    result = r2.retrieve_candidates("query", F, agency="Agency A")
    assert [x["id"] for x in result] == ["B", "A"]


def test_r2_both_paths_empty(active, monkeypatch):
    monkeypatch.setattr(r2, "retrieve", lambda *a, **k: [])
    assert r2.retrieve_candidates("query", F, agency="Unknown") == []


def test_r2_error_is_not_replaced_with_agency_only_results(active, monkeypatch):
    error = RetrievalError("R2", "rate_limit", "test")
    calls = []
    def fail(*args, **kwargs):
        calls.append(1)
        raise error
    monkeypatch.setattr(r2, "retrieve", fail)
    with pytest.raises(RetrievalError) as caught:
        r2.retrieve_candidates("query", F, agency="Agency A")
    assert caught.value is error and caught.value.retryable
    assert len(calls) == 1


@pytest.fixture
def agent_ready(active):
    docs = active["docs"]["R3"]
    docs[0]["metadata"]["title"] = "Reviewed notice"
    dp = active["root"] / "R3_docs.json"
    write(dp, docs)
    active["entries"]["R3"]["documents_sha256"] = sha256(dp)
    write(active["config"], {"schema_version": 1, "sources": active["entries"]})
    path, store = active["stores"]["R3"]
    store["documents_sha256"] = sha256(dp)
    store["records"][0]["agent_fields"] = {
        "biz_seq": 1, "is_reissue": True, "amount_eok": 12.5,
        "info_project": "예", "sme_product": "아니오", "screen_large_company": "예",
    }
    write(path, store)
    return active


def test_agent_metadata_contract(agent_ready, monkeypatch):
    active = agent_ready
    hits = [search_result(active["docs"]["R3"][0], 0.3)]
    before = copy.deepcopy(hits)
    monkeypatch.setattr(r3, "retrieve", lambda *a, **k: hits)
    result = r3.retrieve_for_agent("query", F, reference_path=active["stores"]["R3"][0])
    meta = result[0]["metadata"]
    assert meta["case_ready"] and meta["case_missing_fields"] == []
    assert meta["name"] == "Reviewed notice" and meta["verdict"] == "가능"
    assert meta["signal_codes"] == ["가능-1"] and meta["is_reissue"] is True
    assert meta["amount_eok"] == 12.5
    assert meta["evidence_text"] == "Reviewed reason"
    assert meta["evidence_verified"] is False
    assert result[0]["score"] == 0.3 and hits == before
    assert set(result[0]) == {"id", "text", "score", "metadata"}
    assert all(key in meta for key in r3.ELIGIBILITY_CASE_FIELDS)


@pytest.mark.parametrize("field", ["biz_seq", "is_reissue", "amount_eok"])
def test_agent_missing_required_values_are_not_fabricated(agent_ready, monkeypatch, field):
    active = agent_ready; path, store = active["stores"]["R3"]
    store["records"][0]["agent_fields"][field] = None; write(path, store)
    monkeypatch.setattr(r3, "retrieve", lambda *a, **k: [search_result(active["docs"]["R3"][0])])
    meta = r3.retrieve_for_agent("query", F, reference_path=path)[0]["metadata"]
    assert meta[field] is None and not meta["case_ready"]
    assert field in meta["case_missing_fields"]


@pytest.mark.parametrize("field,value", [("biz_seq", True), ("is_reissue", "아니오"), ("amount_eok", "12.5")])
def test_agent_wrong_types_fail_explicitly(agent_ready, monkeypatch, field, value):
    active = agent_ready; path, store = active["stores"]["R3"]
    store["records"][0]["agent_fields"][field] = value; write(path, store)
    monkeypatch.setattr(r3, "retrieve", lambda *a, **k: [search_result(active["docs"]["R3"][0])])
    with pytest.raises(RetrievalError) as caught:
        r3.retrieve_for_agent("query", F, reference_path=path)
    assert caught.value.reason == "config_error"


def test_agent_pending_retains_hit_without_judgment(agent_ready, monkeypatch):
    active = agent_ready; path, store = active["stores"]["R3"]
    store["records"][0]["review_status"] = "pending"; write(path, store)
    monkeypatch.setattr(r3, "retrieve", lambda *a, **k: [search_result(active["docs"]["R3"][0])])
    result = r3.retrieve_for_agent("query", F, reference_path=path)
    assert len(result) == 1
    meta = result[0]["metadata"]
    assert meta["reference_status"] == "unreviewed" and not meta["case_ready"]
    assert meta["verdict"] is None and meta["signal_codes"] is None
    assert meta["is_reissue"] is None


def test_agent_future_reference_is_not_forwarded(agent_ready, monkeypatch):
    active = agent_ready; path, store = active["stores"]["R3"]
    store["records"][0]["known_at"] = 20270101; write(path, store)
    monkeypatch.setattr(r3, "retrieve", lambda *a, **k: [search_result(active["docs"]["R3"][0])])
    meta = r3.retrieve_for_agent("query", F, reference_path=path)[0]["metadata"]
    assert meta["reference_status"] == "excluded_by_time" and not meta["case_ready"]
    assert meta["verdict"] is None


def test_agent_zero_hits_needs_no_reference_file(monkeypatch):
    monkeypatch.setattr(r3, "retrieve", lambda *a, **k: [])
    assert r3.retrieve_for_agent("query", F, reference_path="missing.json") == []


def test_agent_search_error_is_not_retried(monkeypatch):
    calls = []; error = RetrievalError("R3", "timeout", "test")
    def fail(*a, **k):
        calls.append(1)
        raise error
    monkeypatch.setattr(r3, "retrieve", fail)
    with pytest.raises(RetrievalError) as caught:
        r3.retrieve_for_agent("query", F, reference_path="missing.json")
    assert caught.value is error and len(calls) == 1


def test_agent_case_ready_does_not_claim_scope_verified(agent_ready, monkeypatch):
    active = agent_ready; path, store = active["stores"]["R3"]
    store["records"][0]["scope_limitations"] = None; write(path, store)
    monkeypatch.setattr(r3, "retrieve", lambda *a, **k: [search_result(active["docs"]["R3"][0])])
    meta = r3.retrieve_for_agent("query", F, reference_path=path)[0]["metadata"]
    assert meta["case_ready"] and meta["reference_status"] == "partial"
    assert "scope_limitations" in meta["reference_missing_fields"]


def test_agent_workbook_only_reads_explicit_source_columns(active, monkeypatch, tmp_path):
    from openpyxl import Workbook
    from scripts.retrieval import prepare_r3_data as prep
    path = tmp_path / "cases.xlsx"
    wb = Workbook(); ws = wb.active; ws.title = "公고"
    ws.title = "공고별 선례"
    ws.append(["공고번호", "사업번호", "처음/재공고", "사업금액(억)",
               "[조건] 정보화사업", "[조건] 중기간경쟁제품", "[조건] 화면 대기업SW 참여제한 예외",
               "[결과] 입찰 결과", "메모"])
    ws.append(["CASE", 7, "재공고", 3.5, "예", "아니오", "예", "DO_NOT_COPY", "DO_NOT_COPY"])
    ws2 = wb.create_sheet("새 후보 선례(추가)")
    ws2.append(["공고번호", "번호", "추정가격(원)"])
    ws2.append(["NEW", 999, 999999999])
    wb.save(path); wb.close()
    docs = [document("CASE", source="R3"), document("NEW", source="R3")]
    for d, sheet in zip(docs, ["공고별 선례", "새 후보 선례(추가)"]):
        d["metadata"].update(source_workbook="cases.xlsx", source_sheet=sheet, source_row=2)
    import rag.retrieval_config as config
    monkeypatch.setattr(config, "load_active_documents", lambda source: (docs, "hash"))
    store = prep.build_reference_template(path)
    first, second = store["records"]
    assert first["agent_fields"]["biz_seq"] == 7
    assert first["agent_fields"]["is_reissue"] is True
    assert first["agent_fields"]["amount_eok"] == 3.5
    assert second["agent_fields"]["biz_seq"] is None
    assert second["agent_fields"]["amount_eok"] is None
    assert all(r["review_status"] == "pending" and r["known_at"] is None for r in store["records"])
    assert "DO_NOT_COPY" not in json.dumps(store)