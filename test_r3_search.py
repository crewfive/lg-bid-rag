from rag.paths import data_path
import json
from pathlib import Path

import chromadb

from rag.common import (
    build_where,
    build_predicate,
    validate_filters,
    make_embedding_client,
    RetrievalError,
    from_exception,
)


def main():
    manifest_path = data_path('processed/r3_index_manifest.json')
    config = json.loads(manifest_path.read_text(encoding="utf-8"))

    # 동작 확인용 질문입니다. 정답 파일을 검색 입력으로 사용하지 않습니다.
    query = (
        "소프트웨어사업에서 상호출자제한기업집단 소속 대기업도 "
        "참여할 수 있도록 명시한 예외 인정 조건"
    )

    # 앞서 확인한 전자영장 공고의 날짜와 사업그룹입니다.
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

    # 후보가 없으면 정상 0건으로 종료합니다.
    eligible = collection.get(where=where, include=[])
    candidate_count = len(eligible["ids"])

    print("질문:", query)
    print("전체 색인:", collection.count(), "건")
    print("필터 통과 후보:", candidate_count, "건")

    if candidate_count == 0:
        print("정상 검색: 조건에 맞는 후보가 없습니다.")
        return

    client = make_embedding_client()
    response = client.embeddings.create(
        model=config["embedding_model"],
        input=[query],
    )

    result = collection.query(
        query_embeddings=[response.data[0].embedding],
        n_results=min(5, candidate_count),
        where=where,
        include=["documents", "metadatas", "distances"],
    )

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
        # 검색 후 후보를 제거하는 용도가 아니라 필터 검증입니다.
        if not keep(meta):
            raise RuntimeError(f"필터 위반 결과: {doc_id}")

        print(f"\n[{rank}위] {meta['bid_no']}")
        print("공고명:", meta.get("title", ""))
        print("차수:", meta.get("bid_ord", "미확인"))
        print("known_at:", meta.get("known_at"))
        print("사업그룹:", meta.get("business_group_id"))
        print("거리:", round(distance, 4), "(작을수록 가까움)")
        print("근거 파일:", meta.get("evidence_file", ""))
        print("근거 위치:", meta.get("evidence_location", ""))
        print("검색 문장:", text)

    print("\n검색 완료: 반환된 결과의 날짜·사업그룹 필터 검증 통과")


if __name__ == "__main__":
    try:
        main()
    except RetrievalError:
        raise
    except Exception as exc:
        raise from_exception(exc, source="R3") from exc