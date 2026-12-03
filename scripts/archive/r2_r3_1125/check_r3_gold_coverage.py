from rag.paths import data_path
import json
from collections import defaultdict
from pathlib import Path

from openpyxl import load_workbook
from rag.common import (
    prepare_leak_metadata,
    validate_filters,
    build_predicate,
)

ROOT = Path(__file__).resolve().parents[3]  # 저장소 루트

DOCUMENTS_PATH = data_path('processed/r3_documents_reviewed.json')
GOLD_PATH = ROOT / "정답파일_공유" / "R3_자격선례_정답근거.xlsx"


def clean(value):
    return "" if value is None else str(value).strip()


def main():
    documents = json.loads(
        DOCUMENTS_PATH.read_text(encoding="utf-8")
    )

    by_bid = defaultdict(list)
    for document in documents:
        by_bid[clean(document["metadata"]["bid_no"])].append(document)

    counts = {
        "검사한 연결": 0,
        "후보 존재·값 일치·필터 통과": 0,
        "후보 없음": 0,
        "候補 값 불일치": 0,
        "평가 필터 통과 후보 없음": 0,
        "처리 오류": 0,
    }

    wb = load_workbook(GOLD_PATH, read_only=True, data_only=True)

    try:
        rows = wb["정답표"].iter_rows(values_only=True)
        headers = list(next(rows))

        for row_number, row in enumerate(rows, start=2):
            record = dict(zip(headers, row))
            link_id = clean(record.get("연결_ID"))

            if not link_id:
                continue

            counts["검사한 연결"] += 1
            bid_no = clean(record.get("후보_공고번호"))
            candidates = by_bid.get(bid_no, [])

            if not candidates:
                counts["후보 없음"] += 1
                print(f"[후보 없음] {link_id} / {bid_no}")
                continue

            try:
                # 정답표 값을 공용 함수로 정규화
                target = prepare_leak_metadata(
                    record["평가_posted_at"],
                    record["평가_posted_at"],
                    record["평가_사업그룹"],
                )
                expected = prepare_leak_metadata(
                    record["후보_known_at"],
                    record["후보_known_at"],
                    record["후보_사업그룹"],
                )

                if (
                    target["leak_fields_missing"]
                    or expected["leak_fields_missing"]
                ):
                    raise ValueError("정답표 날짜 또는 사업그룹 누락")

                matching = [
                    doc
                    for doc in candidates
                    if (
                        doc["metadata"]["known_at"]
                        == expected["known_at"]
                        and doc["metadata"]["business_group_id"]
                        == expected["business_group_id"]
                    )
                ]

                if not matching:
                    counts["候補 값 불일치"] += 1
                    print(f"[후보 값 불일치] {link_id} / {bid_no}")
                    print(
                        "  정답표:",
                        expected["known_at"],
                        expected["business_group_id"],
                    )
                    for doc in candidates:
                        meta = doc["metadata"]
                        print(
                            "  검색 데이터:",
                            meta["known_at"],
                            meta["business_group_id"],
                        )
                    continue

                filters = {
                    "mode": "EVALUATION",
                    "target_posted_at": target["posted_at"],
                    "target_business_group_id": (
                        target["business_group_id"]
                    ),
                }

                validate_filters(filters, source="R3")
                keep = build_predicate(filters, source="R3")

                if any(keep(doc["metadata"]) for doc in matching):
                    counts["후보 존재·값 일치·필터 통과"] += 1
                    print(f"[통과] {link_id} / {bid_no}")
                else:
                    counts["평가 필터 통과 후보 없음"] += 1
                    print(f"[필터 제외] {link_id} / {bid_no}")

            except Exception as error:
                counts["처리 오류"] += 1
                print(
                    f"[처리 오류] 정답표 {row_number}행 / "
                    f"{link_id}: {type(error).__name__}: {error}"
                )

    finally:
        wb.close()

    print("\n=== 정답 후보 준비 상태 ===")
    for label, count in counts.items():
        print(f"{label}: {count}")

    print("\n이 검사는 공고번호 기준입니다.")
    print("차수·근거 내용의 일치와 실제 검색 순위는 별도 확인이 필요합니다.")


if __name__ == "__main__":
    main()