from rag.paths import data_path
import json
from pathlib import Path

import chromadb
from kiwipiepy import Kiwi
from rank_bm25 import BM25Okapi

from rag.common import (
    validate_filters,
    build_where,
    build_predicate,
    make_embedding_client,
    rrf,
    RetrievalError,
    from_exception,
)


def main():
    config_path = data_path('processed/r3_index_manifest.json')
    config = json.loads(config_path.read_text(encoding="utf-8"))

    query = (
        "소프트웨어사업에서 상호출자제한기업집단 소속 대기업도 "
        "참여할 수 있도록 명시한 예외 인정 조건"
    )
    filters = {
        "mode": "EVALUATION",
        "target_posted_at": 20260106,
        "target_business_group_id": "BG003",
    }

    validate_filters(filters, source="R3")
    where = build_where(filters, source="R3")
    keep = build_predicate(filters, source="R3")

    db = chromadb.PersistentClient(path=config["chroma_path"])
    collection = db.get_collection(
        name=config["collection_name"],
        embedding_function=None,
    )

    # Chromaに保存した同じ文書を両検索で使用します。
    stored = collection.get(include=["documents", "metadatas"])
    docs = [
        {"id": doc_id, "text": text, "metadata": meta}
        for doc_id, text, meta in zip(
            stored["ids"],
            stored["documents"],
            stored["metadatas"],
        )
    ]
    docs.sort(key=lambda doc: doc["id"])

    # BM25は点数を付ける前に候補を絞ります。
    candidates = [doc for doc in docs if keep(doc["metadata"])]
    by_id = {doc["id"]: doc for doc in candidates}

    # ChromaとPython側のフィルターが同じ候補を選ぶか確認。
    chroma_ids = set(collection.get(where=where, include=[])["ids"])
    if chroma_ids != set(by_id):
        raise RuntimeError("벡터와 BM25의 필터 통과 후보가 다릅니다.")

    print("질문:", query)
    print("전체 색인:", len(docs), "건")
    print("공통 필터 통과 후보:", len(candidates), "건")

    if not candidates:
        print("정상 검색: 조건에 맞는 후보가 없습니다.")
        return

    # 각 검색에서 최대 20건을 가져와 RRF로 합칩니다.
    pool_size = min(20, len(candidates))

    # 1. 벡터 검색: 질문만 임베딩합니다.
    client = make_embedding_client()
    embedding = client.embeddings.create(
        model=config["embedding_model"],
        input=[query],
    ).data[0].embedding

    vector_result = collection.query(
        query_embeddings=[embedding],
        n_results=pool_size,
        where=where,
        include=["distances"],
    )
    vector_ids = vector_result["ids"][0]
    distances = dict(zip(
        vector_ids,
        vector_result["distances"][0],
    ))

    if not set(vector_ids).issubset(by_id):
        raise RuntimeError("벡터 검색 결과에 필터 위반 문서가 있습니다.")

    # 2. BM25: 명사·동사·형용사·영문·숫자 등을 사용합니다.
    # '없다', '않다' 같은 부정 표현도 유지합니다.
    kiwi = Kiwi(num_workers=1)

    def tokenize(text):
        return [
            token.form.lower()
            for token in kiwi.tokenize(text)
            if token.form.strip()
            and token.tag.startswith(
                ("N", "V", "M", "SL", "SN", "XR")
            )
        ]

    tokenized_docs = [tokenize(doc["text"]) for doc in candidates]
    query_tokens = tokenize(query)
    print("질문 토큰:", query_tokens)

    if not any(tokenized_docs):
        raise ValueError("BM25 문서 토큰이 없습니다.")

    bm25 = BM25Okapi(tokenized_docs)
    scores = bm25.get_scores(query_tokens)
    query_terms = set(query_tokens)

    # 일치하는 토큰이 없는 문서는 BM25 순위에 넣지 않습니다.
    matched = [
        i for i, tokens in enumerate(tokenized_docs)
        if query_terms.intersection(tokens)
    ]
    matched.sort(
        key=lambda i: (-float(scores[i]), candidates[i]["id"])
    )
    bm25_ids = [candidates[i]["id"] for i in matched[:pool_size]]
    bm25_scores = {
        candidates[i]["id"]: float(scores[i]) for i in matched
    }

    # 3. 공용 RRF: 점수의 크기 대신 각 검색의 순위를 결합합니다.
    fused = rrf([vector_ids, bm25_ids])
    fused_ids = [doc_id for doc_id, score in fused]
    fused_scores = dict(fused)

    def show(title, ranked_ids, score_map, score_label):
        print(f"\n=== {title}: 상위 5건 ===")
        if not ranked_ids:
            print("검색 결과 0건")
            return

        for rank, doc_id in enumerate(ranked_ids[:5], start=1):
            doc = by_id[doc_id]
            meta = doc["metadata"]
            print(f"\n[{rank}위] {meta['bid_no']}")
            print("공고명:", meta.get("title", ""))
            print(score_label, round(score_map[doc_id], 6))
            print("known_at:", meta.get("known_at"))
            print("사업그룹:", meta.get("business_group_id"))
            print("검색 문장:", doc["text"])

    show("벡터", vector_ids, distances, "거리:")
    show("BM25", bm25_ids, bm25_scores, "BM25 점수:")
    show("RRF 결합", fused_ids, fused_scores, "RRF 점수:")

    report = {
        "query": query,
        "filters": filters,
        "collection_name": config["collection_name"],
        "candidate_count": len(candidates),
        "pool_size": pool_size,
        "vector": [
            {"id": doc_id, "distance": distances[doc_id]}
            for doc_id in vector_ids
        ],
        "bm25": [
            {"id": doc_id, "score": bm25_scores[doc_id]}
            for doc_id in bm25_ids
        ],
        "hybrid": [
            {
                "id": doc_id,
                "text": by_id[doc_id]["text"],
                "score": float(score),
                "metadata": by_id[doc_id]["metadata"],
            }
            for doc_id, score in fused
        ],
    }
    output_path = config_path.with_name("r3_hybrid_smoke_result.json")
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n완료: 동일 후보에 대한 벡터·BM25·RRF 비교")
    print("결과 저장:", output_path)


if __name__ == "__main__":
    try:
        main()
    except RetrievalError:
        raise
    except Exception as exc:
        raise from_exception(exc, source="R3") from exc