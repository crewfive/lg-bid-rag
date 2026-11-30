from rag.paths import data_path
from rag.evaluation_tools import weighted_rrf, provenance
from rag.retrieval_config import default_manifest, r3_search_defaults
import json
from functools import lru_cache
from pathlib import Path

from rag.common import (
    EMBEDDING_MODEL,
    RetrievalError,
    build_predicate,
    build_where,
    chroma_path,
    date_unverified,
    from_exception,
    make_embedding_client,
    rrf,
    validate_filters,
)


DEFAULT_MANIFEST = None


@lru_cache(maxsize=1)
def get_tokenizer():
    from kiwipiepy import Kiwi
    # 같은 프로세스에서 Kiwi를 반복 생성하지 않습니다.
    return Kiwi(num_workers=1)


def tokenize(text):
    return [
        token.form.lower()
        for token in get_tokenizer().tokenize(text)
        if token.form.strip()
        and token.tag.startswith(("N", "V", "M", "SL", "SN", "XR"))
    ]


def retrieve(
    query,
    filters,
    top_k=5,
    *,
    method=None,
    pool_size=20,
    manifest_path=DEFAULT_MANIFEST,
    vector_weight=None, bm25_weight=None,
    trace=None, _source="R3",
):
    """
    R3 선례 검색.

    method:
        vector : 벡터 검색
        bm25   : BM25 검색
        hybrid : 벡터 + BM25를 공용 RRF로 결합
        hybrid_weighted : 가중 RRF, 기본 vector 1 : BM25 2
        None : 활성 설정 사용. 활성 설정이 없으면 hybrid_weighted 1:2

    반환:
        [{"id": ..., "text": ..., "score": ..., "metadata": ...}]

    정상 검색 0건은 [].
    실행 실패는 RetrievalError.
    내부 재시도 없음.
    """
    try:
        if _source not in {"R2", "R3"}: raise ValueError("invalid source")
        validate_filters(filters, source=_source)
        if method is None:
            method, selected_vector, selected_bm25 = r3_search_defaults() if _source == "R3" else ("vector", 1.0, 1.0)
        else:
            selected_vector, selected_bm25 = (1.0, 2.0) if method == "hybrid_weighted" and _source == "R3" else (1.0, 1.0)
        if vector_weight is None:
            vector_weight = selected_vector
        if bm25_weight is None:
            bm25_weight = selected_bm25
        if trace is not None:
            trace.update(selected_method=method, vector_weight=vector_weight, bm25_weight=bm25_weight)
        if manifest_path is None:
            manifest_path = default_manifest(_source)
        weighted_rrf([[], []], (vector_weight, bm25_weight))

        if not isinstance(query, str) or not query.strip():
            raise ValueError("query는 비어 있지 않은 문자열이어야 합니다.")
        if type(top_k) is not int or top_k < 1:
            raise ValueError("top_k는 1 이상의 정수여야 합니다.")
        if type(pool_size) is not int or pool_size < top_k:
            raise ValueError("pool_size는 top_k 이상의 정수여야 합니다.")
        if method not in {"vector", "bm25", "hybrid", "hybrid_weighted", "title_overlap"}:
            raise ValueError("method는 vector, bm25, hybrid, hybrid_weighted, title_overlap 중 하나입니다.")

        import chromadb

        config = json.loads(
            Path(manifest_path).read_text(encoding="utf-8")
        )
        if config["embedding_model"] != EMBEDDING_MODEL:
            raise ValueError("색인 모델과 현재 공용 임베딩 모델이 다릅니다.")

        storage_path = Path(chroma_path(_source))
        indexed_path = Path(config["chroma_path"])
        if storage_path.resolve() != indexed_path.resolve():
            if not __import__("os").environ.get("RAG_CHROMA_PATH"):
                raise ValueError("Chroma 경로 변경 시 RAG_CHROMA_PATH를 명시하세요.")

        db = chromadb.PersistentClient(path=str(storage_path))
        collection = db.get_collection(
            name=config["collection_name"],
            embedding_function=None,
        )

        if collection.count() != config["document_count"]:
            raise ValueError("manifest와 색인 문서 수 불일치")

        where = build_where(filters, source=_source)
        keep = build_predicate(filters, source=_source)

        stored = collection.get(
            include=["documents", "metadatas"]
        )
        candidates = [
            {"id": doc_id, "text": text, "metadata": meta}
            for doc_id, text, meta in zip(
                stored["ids"],
                stored["documents"],
                stored["metadatas"],
            )
            if keep(meta)
        ]
        candidates.sort(key=lambda doc: doc["id"])
        by_id = {doc["id"]: doc for doc in candidates}

        # 두 검색이 같은 후보를 사용하는지 확인합니다.
        chroma_ids = set(
            collection.get(where=where, include=[])["ids"]
        )
        if chroma_ids != set(by_id):
            raise RuntimeError("벡터와 BM25의 필터 후보가 다릅니다.")

        if trace is not None:
            trace.update(indexed_ids=stored["ids"], candidate_ids=list(by_id), collection_name=config["collection_name"], embedding_model=config["embedding_model"], embedding_tokens=0)
        if not candidates:
            return []

        limit = min(pool_size, len(candidates))
        vector_ids = []
        bm25_ids = []
        vector_scores = {}
        bm25_scores = {}

        if method in {"vector", "hybrid", "hybrid_weighted"}:
            client = make_embedding_client()
            response = client.embeddings.create(
                model=config["embedding_model"],
                input=[query],
            )
            embedding = response.data[0].embedding
            if trace is not None:
                trace["embedding_tokens"] = response.usage.total_tokens

            result = collection.query(
                query_embeddings=[embedding],
                n_results=limit,
                where=where,
                include=["distances"],
            )
            vector_ids = result["ids"][0]

            # 모든 반환 score는 클수록 높은 순위가 되도록 합니다.
            # 음수 거리이며, 확률이나 RRF 점수와 같은 척도는 아닙니다.
            vector_scores = {
                doc_id: -float(distance)
                for doc_id, distance in zip(
                    vector_ids, result["distances"][0]
                )
            }

            if not set(vector_ids).issubset(by_id):
                raise RuntimeError("벡터 검색에 필터 위반 결과가 있습니다.")

        if method in {"bm25", "hybrid", "hybrid_weighted", "title_overlap"}:
            corpus = [tokenize(doc["metadata"].get("title", "") if method == "title_overlap" else doc["text"]) for doc in candidates]
            query_tokens = tokenize(query)

            if any(corpus) and query_tokens:
                if method != "title_overlap":
                    from rank_bm25 import BM25Okapi
                scores = ([len(set(tokens) & set(query_tokens)) for tokens in corpus] if method == "title_overlap" else BM25Okapi(corpus).get_scores(query_tokens))
                query_terms = set(query_tokens)

                matched = [
                    i for i, tokens in enumerate(corpus)
                    if query_terms.intersection(tokens)
                ]
                matched.sort(
                    key=lambda i: (
                        -float(scores[i]),
                        candidates[i]["id"],
                    )
                )

                bm25_ids = [
                    candidates[i]["id"] for i in matched[:limit]
                ]
                bm25_scores = {
                    candidates[i]["id"]: float(scores[i])
                    for i in matched
                }

        if trace is not None:
            trace.update(vector_ids=vector_ids, bm25_ids=bm25_ids)

        if method == "hybrid_weighted":
            ranked = weighted_rrf([vector_ids, bm25_ids], (vector_weight, bm25_weight))
            score_type = "weighted_rrf_experiment"
        elif method == "hybrid":
            ranked = rrf([vector_ids, bm25_ids])
            score_type = "rrf"
        elif method == "vector":
            ranked = [
                (doc_id, vector_scores[doc_id])
                for doc_id in vector_ids
            ]
            score_type = "negative_distance"
        else:
            ranked = [
                (doc_id, bm25_scores[doc_id])
                for doc_id in bm25_ids
            ]
            score_type = "title_overlap_count" if method == "title_overlap" else "bm25"

        results = []
        for doc_id, score in ranked[:top_k]:
            doc = by_id[doc_id]
            metadata = dict(doc["metadata"])
            metadata["retrieval_method"] = method
            metadata["score_type"] = score_type
            if method == "hybrid_weighted":
                metadata["retrieval_vector_weight"] = vector_weight
                metadata["retrieval_bm25_weight"] = bm25_weight
            display_source = provenance(metadata)
            metadata["bid_ord_status"] = display_source["bid_ord_status"]
            if not (metadata.get("evidence_file") or metadata.get("source_file")) and display_source["file"]:
                metadata["source_file"] = display_source["file"]
                metadata["source_file_basis"] = "ordinal_source_file: 공고목록·첨부파일 연결 확인"

            if filters["mode"] == "OPERATION":
                unverified = date_unverified(metadata)
                metadata["date_unverified"] = unverified
                metadata["date_notice"] = (
                    "날짜 미확인" if unverified else ""
                )

            results.append({
                "id": doc_id,
                "text": doc["text"],
                "score": float(score),
                "metadata": metadata,
            })

        return results

    except RetrievalError:
        raise
    except Exception as exc:
        raise from_exception(exc, source=_source) from exc


def attach_case_references(search_results, filters, *, reference_path):
    """Convert retrieved ids to Agent cases without changing retrieve() or its ranking.

    Only reviewed, time-eligible fields from a version-bound reference file
    are forwarded. Missing/unreviewed fields stay null; gold is never read.
    """
    from rag.retrieval_config import (
        load_active_documents, load_reference_records, reference_status,
        resolve_selected_documents, document_source, optional_text, text_list,
        source_location, has_source_location, integration_errors,
    )
    validate_filters(filters, source="R3")
    with integration_errors("R3"):
        documents, digest = load_active_documents("R3")
        docs = resolve_selected_documents(search_results, documents, filters, "R3")
        if not docs:
            return []
        records, reference_digest = load_reference_records(reference_path, "R3", digest)
        output = []
        for doc in docs:
            meta = doc["metadata"]
            record = records.get(doc["id"])
            status = reference_status(record, doc, filters)
            case = {
                "id": doc["id"], "summary": None, "judgment": None, "reason": None,
                "signals": None, "scope_limitations": None,
                "source": {"document": document_source(doc), "reference": None},
                "bid_no": meta["bid_no"], "bid_ord": meta["bid_ord"],
                "content_type": meta.get("content_type", "미기재"),
                "evidence_verified": meta.get("evidence_verified") is True,
                "date_unverified": date_unverified(meta),
                "reference_status": status,
                "missing_fields": ["summary", "judgment", "reason", "signals", "scope_limitations"],
                "documents_sha256": digest, "reference_sha256": reference_digest,
            }
            if status == "ready":
                for key in ("summary", "judgment", "reason"):
                    case[key] = optional_text(record.get(key), key)
                case["signals"] = text_list(record.get("signals"), "signals")
                case["scope_limitations"] = text_list(record.get("scope_limitations"), "scope_limitations")
                case["source"]["reference"] = source_location(record.get("source"))
                missing = [k for k in ("summary", "judgment", "reason", "signals", "scope_limitations")
                           if case[k] is None]
                if not has_source_location(case["source"]["reference"]):
                    missing.append("source.reference")
                case["missing_fields"] = missing
                case["reference_status"] = "partial" if missing else "ready"
            output.append(case)
        return output


ELIGIBILITY_CASE_FIELDS = (
    "biz_seq", "name", "bid_no", "is_reissue", "org", "amount_eok",
    "info_project", "sme_product", "screen_large_company", "verdict",
    "signal_codes", "evidence_location", "evidence_text",
)


def _case_field_problems(payload):
    """Validate without coercing unknown values into 0, False or empty strings."""
    import math
    problems = []
    for key in ELIGIBILITY_CASE_FIELDS:
        value = payload.get(key)
        if value is None:
            problems.append(key)
            continue
        if key == "biz_seq":
            valid = type(value) is int and value > 0
        elif key == "is_reissue":
            valid = type(value) is bool
        elif key == "amount_eok":
            valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
        elif key == "signal_codes":
            valid = isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value)
        else:
            valid = isinstance(value, str) and bool(value.strip())
        if not valid:
            raise ValueError("Invalid EligibilityCase field: " + key)
    return problems


def retrieve_for_agent(
    query, filters, top_k=5, *, reference_path,
    method=None, pool_size=20, manifest_path=None,
    vector_weight=None, bm25_weight=None, trace=None,
):
    """One graph call: retrieve, gate references and enrich metadata.

    No retry, fallback or State writes. Unready hits remain visible.
    EligibilityCase conversion and pick_cases policy are Agent-owned.
    """
    from copy import deepcopy
    from rag.retrieval_config import (
        load_active_documents, load_reference_records, integration_errors,
    )
    hits = retrieve(
        query, filters, top_k=top_k, method=method, pool_size=pool_size,
        manifest_path=manifest_path, vector_weight=vector_weight,
        bm25_weight=bm25_weight, trace=trace,
    )
    if not hits:
        return []
    cases = attach_case_references(hits, filters, reference_path=reference_path)
    with integration_errors("R3"):
        documents, digest = load_active_documents("R3")
        records, ref_digest = load_reference_records(reference_path, "R3", digest)
        docs_by_id = {d["id"]: d for d in documents}
        cases_by_id = {c["id"]: c for c in cases}
        output = []
        for hit in hits:
            case = cases_by_id[hit["id"]]
            if case["documents_sha256"] != digest or case["reference_sha256"] != ref_digest:
                raise ValueError("Reference/corpus changed during case attachment")
            meta = docs_by_id[hit["id"]]["metadata"]
            allowed = case["reference_status"] in {"ready", "partial"}
            extra = records.get(hit["id"], {}).get("agent_fields", {}) if allowed else {}
            if not isinstance(extra, dict):
                raise ValueError("agent_fields must be an object")
            payload = {
                "biz_seq": extra.get("biz_seq"),
                "name": meta.get("title") or None,
                "bid_no": meta["bid_no"],
                "is_reissue": extra.get("is_reissue"),
                "org": meta.get("agency") or None,
                "amount_eok": extra.get("amount_eok"),
                "info_project": extra.get("info_project"),
                "sme_product": extra.get("sme_product"),
                "screen_large_company": extra.get("screen_large_company"),
                "verdict": case["judgment"],
                "signal_codes": deepcopy(case["signals"]),
                "evidence_location": meta.get("evidence_location") or None,
                "evidence_text": case["reason"],
            }
            missing = _case_field_problems(payload)
            result = deepcopy(hit)
            result["metadata"].update(payload)
            result["metadata"].update({
                "summary": case["summary"],
                "scope_limitations": deepcopy(case["scope_limitations"]),
                "reference_source": deepcopy(case["source"]),
                "agent_fields_source": deepcopy(records.get(hit["id"], {}).get("agent_fields_source")) if allowed else None,
                "reference_status": case["reference_status"],
                "reference_missing_fields": list(case["missing_fields"]),
                "case_ready": allowed and not missing,
                "case_missing_fields": missing,
                "content_type": case["content_type"],
                "evidence_verified": case["evidence_verified"],
                "documents_sha256": digest,
                "reference_sha256": ref_digest,
            })
            output.append(result)
        return output