from rag.r3 import retrieve


def main():
    query = (
        "소프트웨어사업에서 상호출자제한기업집단 소속 대기업도 "
        "참여할 수 있도록 명시한 예외 인정 조건"
    )
    filters = {
        "mode": "EVALUATION",
        "target_posted_at": 20260106,
        "target_business_group_id": "BG003",
    }

    results = retrieve(
        query=query,
        filters=filters,
        top_k=5,
        method="hybrid",
    )

    print("반환 결과:", len(results), "건")

    for rank, item in enumerate(results, start=1):
        assert set(item) == {"id", "text", "score", "metadata"}
        meta = item["metadata"]

        assert meta["known_at"] < filters["target_posted_at"]
        assert (
            meta["business_group_id"]
            != filters["target_business_group_id"]
        )

        print(
            f"{rank}위 | {meta['bid_no']} | "
            f"점수 {item['score']:.6f} | {meta.get('title', '')}"
        )

    print("\nretrieve() 반환 형식·필터 확인 완료")


if __name__ == "__main__":
    main()