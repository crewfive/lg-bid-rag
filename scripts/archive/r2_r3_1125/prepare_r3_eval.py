from rag.paths import data_path
import csv
import json
from collections import defaultdict
from pathlib import Path

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[3]  # 저장소 루트
GOLD_PATH = ROOT / "정답파일_공유" / "R3_자격선례_정답근거.xlsx"
OUTPUT_DIR = data_path('processed')

QUERY_PATH = OUTPUT_DIR / "r3_eval_queries.csv"
GOLD_OUTPUT_PATH = OUTPUT_DIR / "r3_eval_gold.json"


def as_text(value):
    return "" if value is None else str(value).strip()


def normalize_order(value):
    text = as_text(value)
    if not text:
        raise ValueError("차수가 비어 있습니다.")
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    if not text.isdigit():
        raise ValueError(f"차수 형식 확인 필요: {value}")
    return text.zfill(3)


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # 작성해 둔 질문을 실수로 덮어쓰지 않습니다.
    for path in (QUERY_PATH, GOLD_OUTPUT_PATH):
        if path.exists():
            raise FileExistsError(
                f"이미 파일이 있습니다: {path}\n"
                "기존 파일을 확인하고 별도로 백업한 뒤 실행하세요."
            )

    workbook = load_workbook(
        GOLD_PATH,
        read_only=True,
        data_only=True,
    )

    grouped = defaultdict(list)
    link_ids = set()

    try:
        sheet = workbook["정답표"]
        rows = sheet.iter_rows(values_only=True)
        headers = [as_text(value) for value in next(rows)]

        required = {
            "연결_ID",
            "평가_공고번호",
            "평가_차수",
            "평가_공고명",
            "평가_사업그룹",
            "평가_posted_at",
            "후보_공고번호",
            "후보_차수",
        }
        missing = required - set(headers)
        if missing:
            raise ValueError(f"필수 열이 없습니다: {sorted(missing)}")

        for row_number, row in enumerate(rows, start=2):
            record = dict(zip(headers, row))
            link_id = as_text(record.get("연결_ID"))

            if not link_id:
                continue
            if link_id in link_ids:
                raise ValueError(f"중복 연결_ID: {link_id}")
            link_ids.add(link_id)

            bid_no = as_text(record["평가_공고번호"])
            bid_ord = normalize_order(record["평가_차수"])
            candidate_bid = as_text(record["후보_공고번호"])
            candidate_ord = normalize_order(record["후보_차수"])
            group = as_text(record["평가_사업그룹"])

            if not bid_no or not candidate_bid or not group:
                raise ValueError(f"엑셀 {row_number}행 필수값 누락")

            posted_at = int(record["평가_posted_at"])

            grouped[(bid_no, bid_ord)].append({
                "link_id": link_id,
                "title": as_text(record["평가_공고명"]),
                "target_posted_at": posted_at,
                "target_business_group_id": group,
                "candidate_bid_no": candidate_bid,
                "candidate_bid_ord": candidate_ord,
            })
    finally:
        workbook.close()

    query_rows = []
    gold_rows = []

    for (bid_no, bid_ord), links in sorted(grouped.items()):
        target_values = {
            (
                link["target_posted_at"],
                link["target_business_group_id"],
            )
            for link in links
        }
        if len(target_values) != 1:
            raise ValueError(
                f"{bid_no}/{bid_ord}: 날짜 또는 사업그룹 값이 서로 다릅니다."
            )

        first = links[0]
        query_id = f"R3Q:{bid_no}:{bid_ord}"

        query_rows.append({
            "query_id": query_id,
            "target_bid_no": bid_no,
            "target_bid_ord": bid_ord,
            "target_title": first["title"],
            "target_posted_at": first["target_posted_at"],
            "target_business_group_id": first["target_business_group_id"],
            "query_text": "",
            "query_source_file": "",
            "query_source_location": "",
            "query_source_text": "",
            "query_status": "작성대기",
        })

        gold_rows.append({
            "query_id": query_id,
            "target_bid_no": bid_no,
            "target_bid_ord": bid_ord,
            "links": [
                {
                    "link_id": link["link_id"],
                    "candidate_bid_no": link["candidate_bid_no"],
                    "candidate_bid_ord": link["candidate_bid_ord"],
                }
                for link in links
            ],
        })

    fieldnames = [
        "query_id",
        "target_bid_no",
        "target_bid_ord",
        "target_title",
        "target_posted_at",
        "target_business_group_id",
        "query_text",
        "query_source_file",
        "query_source_location",
        "query_source_text",
        "query_status",
    ]

    with QUERY_PATH.open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(query_rows)

    GOLD_OUTPUT_PATH.write_text(
        json.dumps(gold_rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("정답 연결:", len(link_ids), "개")
    print("평가 공고·차수:", len(query_rows), "개")
    print("질문 작성표:", QUERY_PATH)
    print("별도 채점 자료:", GOLD_OUTPUT_PATH)
    print("\n질문은 아직 작성되지 않았습니다.")
    print("평가 공고 원문을 보고 질문과 출처를 채우세요.")


if __name__ == "__main__":
    main()