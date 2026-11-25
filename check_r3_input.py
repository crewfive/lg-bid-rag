from openpyxl import load_workbook

wb = load_workbook(
    "정답파일_공유/R3_판단선례_초안.xlsx",
    read_only=True,
    data_only=True,
)

targets = [
    ("공고별 선례", "[이유] 근거 문장"),
    ("새 후보 선례(추가)", "[이유] 근거 문장(원문)"),
]

try:
    for sheet_name, evidence_column in targets:
        ws = wb[sheet_name]
        rows = ws.iter_rows(values_only=True)
        headers = list(next(rows))

        bid_index = headers.index("공고번호")
        evidence_index = headers.index(evidence_column)

        record_count = 0
        missing = []

        for row_number, row in enumerate(rows, start=2):
            bid_no = row[bid_index]

            if bid_no is None or not str(bid_no).strip():
                continue

            record_count += 1
            evidence = row[evidence_index]

            if evidence is None or not str(evidence).strip():
                missing.append((row_number, bid_no))

        print(f"\n=== {sheet_name} ===")
        print(f"공고번호 있는 행: {record_count}")
        print(f"근거 문장 빈 행: {len(missing)}")

        for row_number, bid_no in missing:
            print(f"  엑셀 {row_number}행: {bid_no}")

finally:
    wb.close()
    
    
# R3 날짜·사업그룹 점검
from rag.common import prepare_leak_metadata

wb = load_workbook(
    "정답파일_공유/R3_판단선례_초안.xlsx",
    read_only=True,
    data_only=True,
)

targets = [
    ("공고별 선례", "known_at_자격(=posted_at)"),
    ("새 후보 선례(추가)", "known_at"),
]

try:
    for sheet_name, known_at_column in targets:
        ws = wb[sheet_name]
        rows = ws.iter_rows(values_only=True)
        headers = list(next(rows))

        required = [
            "공고번호",
            "posted_at",
            known_at_column,
            "business_group_id",
        ]
        missing_columns = [name for name in required if name not in headers]

        print(f"\n=== 날짜·사업그룹 점검: {sheet_name} ===")

        if missing_columns:
            print("필수 열 없음:", missing_columns)
            continue

        total = 0
        complete = 0
        missing_count = 0
        error_count = 0
        date_difference_count = 0

        for row_number, row in enumerate(rows, start=2):
            record = dict(zip(headers, row))
            bid_no = record["공고번호"]

            if bid_no is None or not str(bid_no).strip():
                continue

            total += 1
            posted_at = record["posted_at"]
            known_at = record[known_at_column]
            group_id = record["business_group_id"]

            try:
                metadata = prepare_leak_metadata(
                    posted_at,
                    known_at,
                    group_id,
                )
            except (ValueError, TypeError) as error:
                error_count += 1
                print(
                    f"[형식 오류] {row_number}행 / {bid_no}\n"
                    f"  posted_at={posted_at!r}, "
                    f"known_at={known_at!r}, "
                    f"business_group_id={group_id!r}\n"
                    f"  이유: {error}"
                )
                continue

            if metadata.get("leak_fields_missing", False):
                missing_count += 1
                print(
                    f"[필수값 누락] {row_number}행 / {bid_no}\n"
                    f"  posted_at={posted_at!r}, "
                    f"known_at={known_at!r}, "
                    f"business_group_id={group_id!r}"
                )
            else:
                complete += 1

                if metadata["posted_at"] != metadata["known_at"]:
                    date_difference_count += 1
                    print(
                        f"[날짜 차이 확인] {row_number}행 / {bid_no}\n"
                        f"  posted_at={metadata['posted_at']}, "
                        f"known_at={metadata['known_at']}"
                    )

        print(f"검사한 행: {total}")
        print(f"필수값 있음·공용 함수 처리 성공: {complete}")
        print(f"필수값 누락: {missing_count}")
        print(f"형식 오류: {error_count}")
        print(f"게시일과 자격 known_at이 다른 행: {date_difference_count}")

finally:
    wb.close()
    
# 공통필드와 R3 날짜·사업그룹 대조
from collections import defaultdict

common_wb = load_workbook(
    "정답파일_공유/공통필드_초안.xlsx",
    read_only=True,
    data_only=True,
)
r3_wb = load_workbook(
    "정답파일_공유/R3_판단선례_초안.xlsx",
    read_only=True,
    data_only=True,
)


def normalize_values(record, known_column):
    meta = prepare_leak_metadata(
        record["posted_at"],
        record[known_column],
        record["business_group_id"],
    )
    return (
        meta["posted_at"],
        meta["known_at"],
        meta["business_group_id"],
    )
    
try:
    common_by_bid = defaultdict(list)
    common_errors = 0

    rows = common_wb["공통필드"].iter_rows(values_only=True)
    headers = list(next(rows))

    for row_number, row in enumerate(rows, start=2):
        record = dict(zip(headers, row))
        bid_no = record.get("공고번호")

        if bid_no is None or not str(bid_no).strip():
            continue

        bid_no = str(bid_no).strip()

        try:
            values = normalize_values(record, "known_at")
        except (ValueError, TypeError) as error:
            common_errors += 1
            print(
                f"[공통필드 처리 오류] {row_number}행 / "
                f"{bid_no}: {error}"
            )
            continue

        common_by_bid[bid_no].append(
            (row_number, record.get("자료"), values)
        )

    targets = [
        ("공고별 선례", "known_at_자격(=posted_at)"),
        ("새 후보 선례(추가)", "known_at"),
    ]

    print("\n비교값 순서: (posted_at, known_at, business_group_id)")
    print(f"공통필드 처리 오류: {common_errors}행")

    for sheet_name, known_column in targets:
        counts = {
            "검사": 0,
            "일치": 0,
            "불일치": 0,
            "공통필드 없음": 0,
            "복수 값 확인 필요": 0,
            "처리 오류": 0,
        }

        rows = r3_wb[sheet_name].iter_rows(values_only=True)
        headers = list(next(rows))

        print(f"\n=== 공통필드 대조: {sheet_name} ===")

        for row_number, row in enumerate(rows, start=2):
            record = dict(zip(headers, row))
            bid_no = record.get("공고번호")

            if bid_no is None or not str(bid_no).strip():
                continue

            bid_no = str(bid_no).strip()
            counts["검사"] += 1

            try:
                r3_values = normalize_values(record, known_column)
            except (ValueError, TypeError) as error:
                counts["처리 오류"] += 1
                print(f"[처리 오류] {row_number}행 / {bid_no}: {error}")
                continue

            # R3는 자격 선례이므로 입찰 결과 시점 자료는 비교에서 제외
            matches = [
                item
                for item in common_by_bid.get(bid_no, [])
                if item[1] != "기준표 결과(같은 공고의 결과 시점)"
            ]

            if not matches:
                counts["공통필드 없음"] += 1
                print(f"[공통필드 없음] R3 {row_number}행 / {bid_no}")
                continue

            distinct_values = {item[2] for item in matches}
            
            if len(distinct_values) > 1:
                counts["복수 값 확인 필요"] += 1
                print(f"[복수 값 확인 필요] R3 {row_number}행 / {bid_no}")
                print(f"  R3: {r3_values}")
                for common_row, source, values in matches:
                    print(
                        f"  공통필드 {common_row}행 / "
                        f"자료={source}: {values}"
                    )
                continue

            common_values = matches[0][2]

            if r3_values == common_values:
                counts["일치"] += 1
            else:
                counts["불일치"] += 1
                print(f"[불일치] R3 {row_number}행 / {bid_no}")
                print(f"  R3: {r3_values}")
                print(f"  공통필드: {common_values}")

        for label, count in counts.items():
            print(f"{label}: {count}행")

finally:
    common_wb.close()
    r3_wb.close()