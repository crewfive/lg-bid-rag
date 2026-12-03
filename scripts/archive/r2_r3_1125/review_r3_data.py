from rag.paths import data_path
import csv
import json
import re
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[3]  # 저장소 루트
DATA_DIR = data_path('processed')

documents = json.loads(
    (DATA_DIR / "r3_documents.json").read_text(encoding="utf-8")
)

# 정답표의 차수는 비교용으로만 읽음
gold_orders = {}

wb = load_workbook(
    ROOT / "정답파일_공유" / "R3_자격선례_정답근거.xlsx",
    read_only=True,
    data_only=True,
)

try:
    rows = wb["정답표"].iter_rows(values_only=True)
    headers = list(next(rows))

    for row in rows:
        record = dict(zip(headers, row))
        bid_no = record.get("후보_공고번호")
        order = record.get("후보_차수")

        if not bid_no or order is None:
            continue

        order = str(order).strip()
        if order.isdigit():
            order = order.zfill(3)

        gold_orders.setdefault(str(bid_no).strip(), set()).add(order)
finally:
    wb.close()


# 해당 단어가 있으면 사람이 확인.
# 단어가 있다는 이유만으로 삭제하지 않음.
review_words = [
    "낙찰", "응찰", "유찰", "개찰",
    "선정 이유", "고른 이유", "1위", "최종 결과",
]

review_rows = []

for document in documents:
    meta = document["metadata"]
    text = document["text"]
    bid_no = meta["bid_no"]

    evidence_file = meta.get("evidence_file", "")
    evidence_location = meta.get("evidence_location", "")

    # '000/파일명'처럼 출처 맨 앞에 명시된 차수만 추출
    detected_orders = set()

    for source in [evidence_file, evidence_location]:
        match = re.match(r"^\s*(\d{3})[/\\]", source)
        if match:
            detected_orders.add(match.group(1))

    expected_orders = gold_orders.get(bid_no, set())

    if not detected_orders:
        order_status = "출처 차수 직접 확인 필요"
    elif len(detected_orders) > 1:
        order_status = "출처 간 차수 다름: 확인 필요"
    elif not expected_orders:
        order_status = "출처 차수 있음 / 정답 후보 아님"
    elif detected_orders == expected_orders:
        order_status = "출처 표기와 정답표 차수 일치"
    else:
        order_status = "정답표와 차수 비교 필요"

    flagged_words = [word for word in review_words if word in text]

    review_rows.append({
        "공고번호": bid_no,
        "공고명": meta.get("title", ""),
        "엑셀 시트": meta["source_sheet"],
        "엑셀 행": meta["source_row"],
        "출처 표기 차수": ", ".join(sorted(detected_orders)),
        "정답표 후보 차수(비교용)": ", ".join(sorted(expected_orders)),
        "차수 점검": order_status,
        "원문 파일": evidence_file,
        "근거 위치": evidence_location,
        "검색 텍스트": text,
        "내용 확인 단어": ", ".join(flagged_words),
        "사람 검토 결과": "",
        "수정 필요 내용": "",
    })

output_path = DATA_DIR / "r3_review.csv"

with output_path.open("w", encoding="utf-8-sig", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=list(review_rows[0]))
    writer.writeheader()
    writer.writerows(review_rows)

print(f"검토용 파일 생성: {output_path}")
print(f"전체: {len(review_rows)}건")
print(
    "출처 차수 미확인:",
    sum(not row["출처 표기 차수"] for row in review_rows),
    "건",
)
print(
    "내용 확인 단어 발견:",
    sum(bool(row["내용 확인 단어"]) for row in review_rows),
    "건",
)
print("원본 엑셀과 검색용 JSON은 변경하지 않았습니다.")