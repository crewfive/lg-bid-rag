from rag.paths import data_path
import csv
import json
from datetime import datetime
from pathlib import Path

from rag.common import RetrievalError
from rag.r3 import retrieve


# 앞서 완료한 평가 결과입니다.
BASE_DIR = data_path('processed/r3_eval_20261122_165019_371913')
METHODS = ("vector", "bm25", "hybrid")


def main():
    old_details = json.loads(
        (BASE_DIR / "details.json").read_text(encoding="utf-8")
    )

    # 당시 실행에 실제 사용한 질문·필터·정답 연결을 그대로 사용합니다.
    targets = [
        row for row in old_details
        if row["method"] == "hybrid"
        and row["status"] == "success"
        and row["missed_links"]
    ]
    old_by_key = {
        (row["query_id"], row["method"]): row
        for row in old_details
    }

    if not targets:
        print("하이브리드에서 놓친 정답 연결이 없습니다.")
        return

    output_dir = BASE_DIR / (
        "rank_diagnosis_"
        + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    )
    output_dir.mkdir(parents=True)

    records = []
    raw_results = []

    print("진단할 질문:", len(targets), "개")
    print("검색 후보 수 유지: pool_size=20")
    print("반환 개수만 변경: top_k=20")

    for target in targets:
        query_id = target["query_id"]
        missed = set(target["missed_links"])
        links = [
            link for link in target["gold_links"]
            if link["link_id"] in missed
        ]

        print(f"\n=== {query_id} ===")

        for method in METHODS:
            try:
                results = retrieve(
                    query=target["query"],
                    filters=target["filters"],
                    top_k=20,
                    method=method,
                    pool_size=20,
                )

                # 반환 개수만 늘렸으므로 상위 5건이 유지되는지 확인합니다.
                old = old_by_key[(query_id, method)]
                old_top5 = [
                    item["id"] for item in old["results"]
                ]
                new_top5 = [
                    item["id"] for item in results[:5]
                ]
                top5_same = old_top5 == new_top5

                print(
                    f"{method}: {len(results)}건 반환 / "
                    f"기존 상위 5건 일치={top5_same}"
                )

                # 같은 공고번호가 여러 문서로 나오면 가장 높은 순위 사용.
                ranks = {}
                for rank, item in enumerate(results, start=1):
                    bid_no = item["metadata"]["bid_no"]
                    ranks.setdefault(bid_no, rank)

                raw_results.append({
                    "query_id": query_id,
                    "method": method,
                    "query": target["query"],
                    "filters": target["filters"],
                    "top5_same": top5_same,
                    "results": results,
                })

                for link in links:
                    bid_no = link["candidate_bid_no"]
                    rank = ranks.get(bid_no)

                    if rank is not None:
                        status = f"{rank}위"
                    else:
                        status = "반환된 상위 20건에 없음"

                    print(
                        f"  {link['link_id']} / {bid_no}: {status}"
                    )
                    records.append({
                        "query_id": query_id,
                        "link_id": link["link_id"],
                        "candidate_bid_no": bid_no,
                        "candidate_bid_ord":
                            link["candidate_bid_ord"],
                        "method": method,
                        "rank": rank if rank is not None else "",
                        "status": status,
                        "top5_same": top5_same,
                        "error": "",
                    })

            except RetrievalError as error:
                state = error.to_state()
                print(f"{method}: 오류 {state}")

                for link in links:
                    records.append({
                        "query_id": query_id,
                        "link_id": link["link_id"],
                        "candidate_bid_no":
                            link["candidate_bid_no"],
                        "candidate_bid_ord":
                            link["candidate_bid_ord"],
                        "method": method,
                        "rank": "",
                        "status": "검색 오류",
                        "top5_same": "",
                        "error": json.dumps(
                            state, ensure_ascii=False
                        ),
                    })

            # 진행 중 결과도 저장합니다.
            (output_dir / "retrieved_top20.json").write_text(
                json.dumps(
                    raw_results, ensure_ascii=False, indent=2
                ),
                encoding="utf-8",
            )
            with (output_dir / "gold_ranks.csv").open(
                "w", encoding="utf-8-sig", newline=""
            ) as file:
                writer = csv.DictWriter(
                    file,
                    fieldnames=[
                        "query_id",
                        "link_id",
                        "candidate_bid_no",
                        "candidate_bid_ord",
                        "method",
                        "rank",
                        "status",
                        "top5_same",
                        "error",
                    ],
                )
                writer.writeheader()
                writer.writerows(records)

    print("\n진단 완료:", output_dir)
    print("기존 평가 결과는 변경하지 않았습니다.")
    print("순위는 공고번호 기준이며, 차수 일치 여부는 별도입니다.")


if __name__ == "__main__":
    main()