"""Recompute saved development evaluations and compare local index contents."""
import csv
import json
from pathlib import Path
from collections import Counter
from rag.common import build_predicate
from rag.evaluation_tools import rank_of, provenance
from rag.retrieval_config import sha256


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def evaluation_audit(folder, source):
    folder = Path(folder)
    summary = load(folder / "summary.json")
    docs = load(folder / "documents_snapshot.json")
    gold = load(folder / "gold_snapshot.json")
    details = load(folder / "details.json")
    with (folder / "queries_snapshot.csv").open(encoding="utf-8-sig", newline="") as stream:
        queries = list(csv.DictReader(stream))
    for key, expected in summary["hashes"].items():
        suffix = ".csv" if key == "queries" else ".json"
        if sha256(folder / (key + "_snapshot" + suffix)) != expected:
            raise ValueError("평가 스냅샷 해시 불일치: " + key)
    qids = {q["query_id"] for q in queries}
    gold_map = {g["query_id"]: g["links"] for g in gold}
    if len(qids) != len(queries) or set(gold_map) != qids or len(gold_map) != len(gold):
        raise ValueError("질문·정답 ID 중복/불일치")
    total = sum(len(g["links"]) for g in gold)
    if not total or any(not x for x in gold_map.values()):
        raise ValueError("빈 평가 정답")
    index_ids = {d["id"] for d in docs}
    if len(index_ids) != len(docs):
        raise ValueError("평가 문서 ID 중복")
    audits = {}
    ranks = []
    for method, score in summary["methods"].items():
        records = [d for d in details if d["method"] == method]
        if len(records) != len(queries) or {r["query_id"] for r in records} != qids:
            raise ValueError("평가 실행 기록 부족/중복: " + method)
        hits = ordinal_hits = 0
        macro = []
        reasons = Counter()
        for record in records:
            if record["status"] != "success":
                raise ValueError("오류가 남은 평가: " + method)
            links = gold_map[record["query_id"]]
            if record["gold_links"] != links:
                raise ValueError("상세 결과와 정답 스냅샷 불일치")
            query = next(q for q in queries if q["query_id"] == record["query_id"])
            filters = {"mode": "EVALUATION", "target_posted_at": int(query["target_posted_at"]),
                       "target_business_group_id": query["target_business_group_id"]}
            if record["filters"] != filters:
                raise ValueError("상세 결과 필터와 질문 스냅샷 불일치")
            keep = build_predicate(filters, source=source)
            eligible = [d for d in docs if keep(d["metadata"])]
            if set(record["trace"]["indexed_ids"]) != index_ids:
                raise ValueError("평가 trace 색인 ID 불일치")
            if method != "legacy_title" and set(record["trace"]["candidate_ids"]) != {d["id"] for d in eligible}:
                raise ValueError("평가 trace 후보와 필터 불일치")
            if any(not keep(r["metadata"]) for r in record["results"]):
                raise ValueError("평가 반환 결과 필터 위반")
            h = sum(rank_of(record["results"][:5], l["candidate_bid_no"]) is not None for l in links)
            oh = sum(rank_of(record["results"][:5], l["candidate_bid_no"], l["candidate_bid_ord"]) is not None for l in links)
            hits += h
            ordinal_hits += oh
            macro.append(h / len(links))
            for link in links:
                present = [d for d in eligible if d["metadata"].get("bid_no") == link["candidate_bid_no"]
                           and str(d["metadata"].get("bid_ord")) == str(link["candidate_bid_ord"])]
                if not present:
                    raise ValueError("정답 후보의 입력·필터·차수 확인 필요: " + link["link_id"])
                rank = rank_of(record["results"], link["candidate_bid_no"])
                reason = "상위 5건 회수" if rank and rank <= 5 else "후순위 회수" if rank else "필터 통과·반환 범위 밖"
                reasons[reason] += 1
                ranks.append({"source": source, "method": method, "query_id": record["query_id"],
                              "link_id": link["link_id"], "candidate_bid_no": link["candidate_bid_no"],
                              "rank": rank, "reason": reason})
        if score["errors"] or score["matched_links"] != hits or score["ordinal_value_hits"] != ordinal_hits or score["total_links"] != total:
            raise ValueError("평가 요약 건수 재집계 불일치")
        if abs(score["micro_recall_at_5"] - hits / total) > 1e-12 or abs(score["macro_recall_at_5"] - sum(macro) / len(macro)) > 1e-12:
            raise ValueError("평가 회수율 재집계 불일치")
        audits[method] = {"matched_links": hits, "ordinal_value_hits": ordinal_hits,
                          "total_links": total, "diagnosis": dict(reasons)}
    if len(details) != len(queries) * len(summary["methods"]):
        raise ValueError("예상하지 않은 상세 실행 기록")
    return {"summary": summary, "queries": queries, "documents": docs,
            "details": details, "audit": audits, "ranks": ranks}


def verify_index(manifest_path, documents_path, source):
    import chromadb
    from rag.common import chroma_path, EMBEDDING_MODEL
    manifest = load(manifest_path)
    docs = load(documents_path)
    if manifest["embedding_model"] != EMBEDDING_MODEL or manifest["input_sha256"] != sha256(documents_path):
        raise ValueError("색인 모델 또는 입력 해시 불일치")
    storage = chroma_path(source)
    if not (storage / "chroma.sqlite3").is_file():
        raise FileNotFoundError("Chroma DB 없음; python -m scripts.retrieval.build_retrieval_index로 최초 색인을 생성하세요.")
    c = chromadb.PersistentClient(path=str(storage)).get_collection(manifest["collection_name"], embedding_function=None)
    got = c.get(include=["documents", "metadatas"])
    indexed = {i: (t, m) for i, t, m in zip(got["ids"], got["documents"], got["metadatas"])}
    expected = {d["id"]: (d["text"], d["metadata"]) for d in docs}
    if len(expected) != len(docs) or len(indexed) != manifest["document_count"] or indexed != expected:
        raise ValueError("JSON과 실제 색인 내용·metadata 불일치")
    return {"count": len(indexed), "collection": manifest["collection_name"],
            "documents_sha256": sha256(documents_path), "manifest_sha256": sha256(manifest_path)}


def check_results(results, filters, source):
    keep = build_predicate(filters, source=source)
    checked = []
    for r in results:
        if set(r) != {"id", "text", "score", "metadata"} or not r["text"].strip() or not keep(r["metadata"]):
            raise ValueError("반환 계약/필터 불일치")
        p = provenance(r["metadata"])
        if not p["file"] or not p["location"] or p["bid_ord"] == "미확인":
            raise ValueError("검색 결과 출처 파일·위치·차수 누락: " + r["id"])
        checked.append({"id": r["id"], "bid_no": r["metadata"].get("bid_no"), **p})
    return checked
