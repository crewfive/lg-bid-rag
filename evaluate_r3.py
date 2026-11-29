from rag.paths import data_path
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

from rag.common import RetrievalError
from rag.r3 import retrieve


DATA_DIR = data_path('processed')
METHODS = ("vector", "bm25", "hybrid")


def main():
    query_path = DATA_DIR / "r3_eval_queries.csv"
    gold_path = DATA_DIR / "r3_eval_gold.json"

    with query_path.open(encoding="utf-8-sig", newline="") as file:
        queries = list(csv.DictReader(file))

    gold_rows = json.loads(gold_path.read_text(encoding="utf-8"))
    gold = {row["query_id"]: row for row in gold_rows}

    query_ids = [row["query_id"] for row in queries]
    if len(query_ids) != len(set(query_ids)):
        raise ValueError("질문 ID가 중복됩니다.")
    if len(gold) != len(gold_rows):
        raise ValueError("정답 자료의 질문 ID가 중복됩니다.")
    if set(query_ids) != set(gold):
        raise ValueError("질문과 정답 자료의 ID가 다릅니다.")

    for row in queries:
        if row["query_status"].strip() != "확정":
            raise ValueError(f"미확정 질문: {row['query_id']}")
        if not row["query_text"].strip():
            raise ValueError(f"빈 질문: {row['query_id']}")
        if not gold[row["query_id"]]["links"]:
            raise ValueError(f"정답 연결 없음: {row['query_id']}")

    total_links = sum(len(row["links"]) for row in gold_rows)
    print("평가 질문:", len(queries), "개")
    print("정답 연결:", total_links, "개")
    print("평가 기준: 상위 5개 검색 문서의 공고번호")
    print("검색 방식: vector / bm25 / hybrid")

    run_dir = DATA_DIR / (
        "r3_eval_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    )
    run_dir.mkdir(parents=True)

    # 사용한 질문과 정답을 보관합니다.
    (run_dir / "queries_snapshot.csv").write_bytes(query_path.read_bytes())
    (run_dir / "gold_snapshot.json").write_bytes(gold_path.read_bytes())

    details = []
    summary = {}

    for method in METHODS:
        hit_links = 0
        successful_queries = 0
        error_queries = 0
        per_query_recalls = []

        print(f"\n=== {method} ===")

        for number, row in enumerate(queries, start=1):
            query_id = row["query_id"]
            links = gold[query_id]["links"]

            filters = {
                "mode": "EVALUATION",
                "target_posted_at": int(row["target_posted_at"]),
                "target_business_group_id":
                    row["target_business_group_id"].strip(),
            }

            record = {
                "method": method,
                "query_id": query_id,
                "query": row["query_text"],
                "filters": filters,
                "gold_links": links,
            }

            try:
                # 정답 후보나 연결 이유는 retrieve에 전달하지 않습니다.
                results = retrieve(
                    query=row["query_text"],
                    filters=filters,
                    top_k=5,
                    method=method,
                    pool_size=20,
                )

                returned_bids = {
                    item["metadata"]["bid_no"] for item in results
                }
                matched = [
                    link["link_id"]
                    for link in links
                    if link["candidate_bid_no"] in returned_bids
                ]
                missed = [
                    link["link_id"]
                    for link in links
                    if link["candidate_bid_no"] not in returned_bids
                ]

                recall = len(matched) / len(links)
                hit_links += len(matched)
                successful_queries += 1
                per_query_recalls.append(recall)

                record.update({
                    "status": "success",
                    "matched_links": matched,
                    "missed_links": missed,
                    "recall_at_5": recall,
                    "results": results,
                })

                print(
                    f"[{number}/{len(queries)}] "
                    f"{row['target_bid_no']} "
                    f"정답 {len(matched)}/{len(links)}"
                )

            except RetrievalError as error:
                error_queries += 1
                record.update({
                    "status": "error",
                    "error": error.to_state(),
                })
                print(
                    f"[오류] {row['target_bid_no']}: "
                    f"{error.to_state()}"
                )

            details.append(record)

            # 중간에 중단돼도 완료된 결과는 남깁니다.
            (run_dir / "details.json").write_text(
                json.dumps(details, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        complete = error_queries == 0
        summary[method] = {
            "complete": complete,
            "successful_queries": successful_queries,
            "error_queries": error_queries,
            "matched_links": hit_links,
            "total_links": total_links,
            # 오류가 있으면 전체 성능 수치를 확정하지 않습니다.
            "micro_recall_at_5":
                hit_links / total_links if complete else None,
            "macro_recall_at_5":
                sum(per_query_recalls) / len(queries)
                if complete else None,
        }

    output = {
        "evaluation_type": "개발용 평가",
        "matching_basis": "공고번호; 차수 일치 여부는 별도",
        "top_k": 5,
        "pool_size": 20,
        "query_count": len(queries),
        "gold_link_count": total_links,
        "query_sha256":
            hashlib.sha256(query_path.read_bytes()).hexdigest(),
        "methods": summary,
    }
    (run_dir / "summary.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n=== 최종 결과 ===")
    for method, values in summary.items():
        if not values["complete"]:
            print(
                f"{method}: 오류 {values['error_queries']}건 "
                "— 전체 평가 미완료"
            )
            continue

        print(
            f"{method}: "
            f"{values['matched_links']}/{total_links} 연결 회수 | "
            f"Micro Recall@5 "
            f"{values['micro_recall_at_5']:.1%} | "
            f"Macro Recall@5 "
            f"{values['macro_recall_at_5']:.1%}"
        )

    print("\n결과 폴더:", run_dir)


if __name__ == "__main__":
    main()