from rag.paths import data_path
from pathlib import Path
from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[3]  # 저장소 루트
SHARED = ROOT / "정답파일_공유"
DOCUMENTS = data_path('documents/공고문서')

files = [
    SHARED / "R2_유사공고_정답근거.xlsx",
    SHARED / "공통필드_초안.xlsx",
]

print("=== 원문 폴더 ===")
print("경로:", DOCUMENTS)
print("존재:", DOCUMENTS.is_dir())

print("\n=== 공고·추가수집 목록 ===")
for name in ("공고목록.csv", "제안요청서_추가수집.csv"):
    path = SHARED / name
    print(name, ":", "있음" if path.is_file() else "이 위치에 없음")

for path in files:
    print(f"\n=== {path.name} ===")

    if not path.is_file():
        print("파일 없음:", path)
        continue

    workbook = load_workbook(
        path,
        read_only=True,
        data_only=True,
    )

    try:
        for sheet in workbook.worksheets:
            print(
                f"\n시트: {sheet.title} / "
                f"행: {sheet.max_row} / 열: {sheet.max_column}"
            )

            for number, row in enumerate(
                sheet.iter_rows(
                    min_row=1,
                    max_row=2,
                    values_only=True,
                ),
                start=1,
            ):
                print(f"{number}행:", row)
    finally:
        workbook.close()

print("\n확인 완료: 파일을 수정하거나 API를 호출하지 않았습니다.")

print("\n=== R2 원문 파일 확인 ===")

gold_path = SHARED / "R2_유사공고_정답근거.xlsx"
workbook = load_workbook(
    gold_path,
    read_only=True,
    data_only=True,
)

try:
    sheet = workbook["근거위치"]
    rows = sheet.iter_rows(values_only=True)
    headers = list(next(rows))

    total = 0
    found = 0

    for row in rows:
        record = dict(zip(headers, row))
        bid_no = record.get("공고번호")
        relative_file = record.get("차수_원본파일명")

        if not bid_no:
            continue

        total += 1
        bid_no = str(bid_no).strip()

        if not relative_file:
            print(
                "[경로 없음]",
                record.get("연결_ID"),
                record.get("역할"),
                bid_no,
            )
            continue

        relative_file = str(relative_file).strip().replace("\\", "/")
        path = DOCUMENTS / bid_no / relative_file

        exists = path.is_file()
        found += int(exists)

        print(
            "[있음]" if exists else "[파일 없음]",
            record.get("연결_ID"),
            record.get("역할"),
            bid_no,
        )
        print(" ", path)

    print(
        f"\n근거 행: {total} / "
        f"파일 있음: {found} / "
        f"확인 필요: {total - found}"
    )
finally:
    workbook.close()
    
print("\n=== R2-002 평가용 날짜·사업그룹 ===")

workbook = load_workbook(
    SHARED / "R2_유사공고_정답근거.xlsx",
    read_only=True,
    data_only=True,
)

try:
    rows = workbook["정답표"].iter_rows(values_only=True)
    headers = list(next(rows))

    for row in rows:
        record = dict(zip(headers, row))

        if record.get("연결_ID") != "R2-002":
            continue

        fields = [
            "평가_공고번호",
            "평가_차수",
            "평가_공고명",
            "평가_사업그룹",
            "평가_posted_at",
            "후보_공고번호",
            "후보_차수",
            "후보_공고명",
            "후보_사업그룹",
            "후보_known_at",
        ]

        for field in fields:
            print(f"{field}: {record.get(field)}")
finally:
    workbook.close()