from rag.paths import data_path
import json
from pathlib import Path

import chromadb
from rag.common import (
    make_embedding_client,
    validate_filters,
    build_where,
    build_predicate,
)

BASE = data_path('processed')

QUERY = (
    "초거대 AI 연구를 위해 국내 GPU 클라우드 자원을 제공하고, "
    "연구자별 자원 할당과 개발환경 구성, 사용량 모니터링, "
    "장애 대응·기술지원·교육 및 이용실적 보고를 수행한 과거 사업을 찾아줘. "
    "H100 동등 이상 GPU, 다중 GPU 클러스터와 고속 네트워크, "
    "고정 또는 동적 할당 운영 조건도 비교해줘."
)

FILTERS = {
    "mode": "EVALUATION",
    "target_posted_at": 20260504,
    "target_business_group_id": "BG061",
}


def main():
    manifest = json.loads(
        (BASE / "r2_smoke_index_manifest.json").read_text(encoding="utf-8")
    )
    documents = json.loads(
        Path(manifest["input_file"]).read_text(encoding="utf-8")
    )

    validate_filters(FILTERS, source="R2")
    where = build_where(FILTERS, {}, source="R2")
    keep = build_predicate(FILTERS, {}, source="R2")

    candidates = [doc for doc in documents if keep(doc["metadata"])]

    print("질문:", QUERY)
    print("전체 문서:", len(documents), "건")
    print("필터 통과 후보:", len(candidates), "건")

    if not candidates:
        print("정상 검색: 후보가 없어 API 호출 없이 종료합니다.")
        return

    db = chromadb.PersistentClient(path=manifest["chroma_path"])
    collection = db.get_collection(name=manifest["collection_name"])

    client = make_embedding_client()
    response = client.embeddings.create(
        model=manifest["embedding_model"],
        input=[QUERY],
    )

    result = collection.query(
        query_embeddings=[response.data[0].embedding],
        n_results=min(4, len(candidates)),
        where=where,
        include=["documents", "metadatas", "distances"],
    )

    results = []

    print("\n=== 검색 결과 ===")
    for rank, (doc_id, text, meta, distance) in enumerate(
        zip(
            result["ids"][0],
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0],
        ),
        start=1,
    ):
        if not keep(meta):
            raise RuntimeError(f"필터를 통과하지 못한 문서가 반환됐습니다: {doc_id}")

        print(f"\n[{rank}위] {meta['bid_no']} / {meta['title']}")
        print("거리:", round(distance, 6), "(작을수록 가까움)")
        print("known_at:", meta["known_at"])
        print("사업그룹:", meta["business_group_id"])
        print("근거 파일:", meta["source_file"])
        print("과업 요약:", text)

        results.append({
            "rank": rank,
            "id": doc_id,
            "text": text,
            "distance": distance,
            "metadata": meta,
        })

    # 검색이 끝난 뒤 확인할 대상. 질문이나 검색 점수에 사용하지 않음.
    expected_bid = "R25BK00727391"
    expected_rank = next(
        (
            item["rank"]
            for item in results
            if item["metadata"]["bid_no"] == expected_bid
        ),
        None,
    )

    output = {
        "query": QUERY,
        "filters": FILTERS,
        "collection_name": manifest["collection_name"],
        "candidate_count": len(candidates),
        "results": results,
        "expected_bid_no": expected_bid,
        "expected_rank": expected_rank,
        "limitation": "후보 4건의 벡터 검색 동작 확인. RFP 개별 공개 시점 미확인.",
    }

    output_path = BASE / "r2_smoke_search_result.json"
    output_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n과거 GPU 공고 순위:", expected_rank or "검색 결과에 없음")
    print("결과 저장:", output_path)


if __name__ == "__main__":
    main()