"""R2 retrieval with agency supplementation; selected-field lookup is separate."""
from copy import deepcopy
import math

from rag.common import build_predicate, date_unverified, validate_filters, RetrievalError
from rag.retrieval_config import (
    load_active_documents, load_reference_records, reference_status,
    resolve_selected_documents, optional_text, source_location,
    has_source_location, integration_errors,
)

def retrieve(query, filters, top_k=5, *, method="vector", pool_size=20, manifest_path=None, vector_weight=1.0, bm25_weight=1.0, trace=None):
    from rag.r3 import retrieve as _retrieve
    return _retrieve(query, filters, top_k, method=method, pool_size=pool_size,
        manifest_path=manifest_path, vector_weight=vector_weight,
        bm25_weight=bm25_weight, trace=trace, _source="R2")


def _metadata(doc, filters):
    meta = deepcopy(doc["metadata"])
    if filters["mode"] == "OPERATION":
        missing = date_unverified(meta)
        meta.update(date_unverified=missing, date_notice="날짜 미확인" if missing else "")
    return meta


def search_same_agency(agency, filters, limit=5):
    """Exact trimmed agency match within the active R2 corpus; no API call.

    Most recent posted_at first, then id. This ordering is a proposed policy,
    not a measured similarity score. An unknown agency is invalid input.
    """
    validate_filters(filters, source="R2")
    if not isinstance(agency, str) or not agency.strip() or type(limit) is not int or limit < 1:
        raise RetrievalError("R2", "invalid_filter", "Nonempty agency and positive integer limit required")
    with integration_errors("R2"):
        documents, digest = load_active_documents("R2")
        keep = build_predicate(filters, source="R2")
        matches = [d for d in documents if keep(d["metadata"])
                   and isinstance(d["metadata"].get("agency"), str)
                   and d["metadata"]["agency"].strip() == agency.strip()]
        matches.sort(key=lambda d: (-d["metadata"]["posted_at"], d["id"]))
        return [{"id": d["id"], "text": d["text"], "metadata": _metadata(d, filters),
                 "semantic_score": None, "search_routes": ["same_agency"],
                 "documents_sha256": digest} for d in matches[:limit]]


def merge_candidate_pools(search_results, agency_results, filters):
    """Keep search order, append agency-only candidates and merge route labels.

    Inputs must come from the same current corpus. All ids are rechecked.
    Failure of either search must be handled by the caller, not converted to [].
    """
    validate_filters(filters, source="R2")
    with integration_errors("R2"):
        documents, digest = load_active_documents("R2")
        outputs, by_notice = [], {}
        for route, items in (("semantic", search_results), ("same_agency", agency_results)):
            canonical = resolve_selected_documents(items, documents, filters, "R2")
            by_id = {d["id"]: d for d in canonical}
            for item in items:
                if not isinstance(item, dict):
                    raise RetrievalError("R2", "invalid_filter", "Candidate pools must contain result dictionaries")
                doc = by_id[item["id"]]
                if item.get("text") != doc["text"]:
                    raise RetrievalError("R2", "invalid_filter", "Candidate text differs from the active corpus")
                if route == "same_agency" and item.get("documents_sha256") != digest:
                    raise RetrievalError("R2", "invalid_filter", "Agency candidates belong to another corpus version")
                score = None
                if route == "semantic":
                    score = item.get("score")
                    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
                        raise RetrievalError("R2", "invalid_filter", "Search result needs a finite numeric score")
                    # Reject stale candidates with changed filter/identity metadata.
                    supplied = item.get("metadata", {})
                    for key, value in doc["metadata"].items():
                        if supplied.get(key) != value:
                            raise RetrievalError("R2", "invalid_filter", "Search metadata differs from the active corpus")
                meta = doc["metadata"]
                key = doc["id"]
                if key in by_notice:
                    if route not in by_notice[key]["search_routes"]:
                        by_notice[key]["search_routes"].append(route)
                    continue
                result = {"id": doc["id"], "text": doc["text"], "metadata": _metadata(doc, filters),
                          "semantic_score": float(score) if score is not None else None,
                          "score_type": item.get("metadata", {}).get("score_type") if route == "semantic" else None,
                          "search_routes": [route], "documents_sha256": digest}
                outputs.append(result)
                by_notice[key] = result
        return outputs


def get_suitability_references(selected_notices, filters, *, reference_path,
                               allowed_candidate_ids):
    """Look up reviewed field references for ids actually offered to the matcher.

    Missing/unchecked/future references are explicit states. No bid-result query
    is performed, so unavailable bid results cannot remove these references.
    """
    validate_filters(filters, source="R2")
    with integration_errors("R2"):
        documents, digest = load_active_documents("R2")
        docs = resolve_selected_documents(selected_notices, documents, filters, "R2")
        allowed = {d["id"] for d in resolve_selected_documents(
            allowed_candidate_ids, documents, filters, "R2")}
        if any(d["id"] not in allowed for d in docs):
            raise RetrievalError("R2", "invalid_filter", "Matcher selected an id outside the candidate pool")
        if not docs:
            return []
        records, reference_digest = load_reference_records(reference_path, "R2", digest)
        output = []
        for doc in docs:
            record = records.get(doc["id"])
            status = reference_status(record, doc, filters)
            fields, missing = [], []
            if status == "ready":
                if not isinstance(record.get("fields"), list):
                    raise ValueError("fields must be a list")
                names = set()
                for field in record["fields"]:
                    name = optional_text(field.get("name"), "name")
                    value = field.get("value")
                    if not name or name in names or value not in ("Y", "N", None):
                        raise ValueError("Invalid/duplicate field name or Y/N value")
                    names.add(name)
                    reason = optional_text(field.get("reason"), "reason")
                    src = source_location(field.get("source"))
                    evidence = source_location(field.get("evidence_source"))
                    absent = [key for key, ok in (("value", value is not None), ("reason", bool(reason)),
                              ("source", has_source_location(src)), ("evidence_source", has_source_location(evidence))) if not ok]
                    missing.extend(name + ":" + key for key in absent)
                    fields.append({"name": name, "value": value, "reason": reason,
                                   "source": src, "evidence_source": evidence,
                                   "missing_fields": absent})
                if not fields:
                    missing.append("fields")
                status = "partial" if missing else "ready"
            output.append({"id": doc["id"], "bid_no": doc["metadata"]["bid_no"],
                           "bid_ord": doc["metadata"]["bid_ord"], "fields": fields,
                           "reference_status": status, "missing_fields": missing,
                           "documents_sha256": digest, "reference_sha256": reference_digest})
        return output


def retrieve_candidates(
    query, filters, top_k=5, *, agency, agency_limit=5,
    method="vector", pool_size=20, manifest_path=None,
    vector_weight=1.0, bm25_weight=1.0, trace=None,
):
    """Search and supplement agency candidates in one call; no retry here."""
    agency_results = search_same_agency(agency, filters, limit=agency_limit)
    search_results = retrieve(
        query, filters, top_k=top_k, method=method, pool_size=pool_size,
        manifest_path=manifest_path, vector_weight=vector_weight,
        bm25_weight=bm25_weight, trace=trace,
    )
    combined = merge_candidate_pools(search_results, agency_results, filters)
    search_by_id = {item["id"]: item for item in search_results}
    results = []
    for item in combined:
        original = search_by_id.get(item["id"])
        metadata = deepcopy(original["metadata"] if original else item["metadata"])
        metadata.update(
            score_type=item["score_type"],
            search_routes=list(item["search_routes"]),
            documents_sha256=item["documents_sha256"],
        )
        results.append({
            "id": item["id"], "text": item["text"],
            "score": item["semantic_score"], "metadata": metadata,
        })
    return results