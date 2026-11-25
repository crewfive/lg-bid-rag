from rag.paths import data_path
import json
from pathlib import Path

from openpyxl import load_workbook
from rag.common import prepare_leak_metadata


# 이 스크립트가 저장된 저장소 폴더
ROOT = Path(__file__).resolve().parent

INPUT_FILE = ROOT / "정답파일_공유" / "R3_판단선례_초안.xlsx"

# 생성한 데이터는 저장소 밖에 보관
OUTPUT_DIR = data_path('processed')

SHEETS = [
    {
        "name": "공고별 선례",
        "title": "사업명",
        "known_at": "known_at_자격(=posted_at)",
        "evidence": "[이유] 근거 문장",
        "judgment": "[판정] 판단",
        "signal": "[판정] 적용한 신호",
        "file": None,
        "conditions": [
            "[조건] 정보화사업",
            "[조건] 중기간경쟁제품",
            "[조건] 화면 대기업SW 참여제한 예외",
        ],
    },
    {
        "name": "새 후보 선례(추가)",
        "title": "공고명",
        "known_at": "known_at",
        "evidence": "[이유] 근거 문장(원문)",
        "judgment": "[판정] 확정 판정",
        "signal": "[판정] 신호",
        "file": "[이유] 파일",
        "conditions": ["다른 신호(지역제한 등)"],
    },
]


def clean(value):
    """빈 셀은 빈 문자열로 바꾸고 앞뒤 공백을 제거."""
    return "" if value is None else str(value).strip()


def main():
    documents = []
    held = []
    counts = {}

    wb = load_workbook(
        INPUT_FILE,
        read_only=True,
        data_only=True,
    )

    try:
        for spec in SHEETS:
            sheet_name = spec["name"]
            rows = wb[sheet_name].iter_rows(values_only=True)
            headers = list(next(rows))
            counts[sheet_name] = {"생성": 0, "보류": 0}

            required = [
                "공고번호",
                "business_group_id",
                "posted_at",
                spec["known_at"],
                spec["title"],
                spec["evidence"],
            ]
            absent = [name for name in required if name not in headers]
            if absent:
                raise ValueError(f"{sheet_name}: 필수 열 없음 {absent}")

            for row_number, row in enumerate(rows, start=2):
                record = dict(zip(headers, row))
                bid_no = clean(record.get("공고번호"))

                if not bid_no:
                    continue

                evidence = clean(record.get(spec["evidence"]))
                # PDF 원문에서 확인한 업종 등록 조항
                if bid_no == "R26BK01313224":
                    evidence = (
                        "2-1. 「국가종합전자조달시스템입찰참가자격등록규정」에 "
                        "의하여 나라장터(G2B)에 입찰서제출 마감일 전일까지 "
                        "전자금융업(전자지급결제대행에관한업무)"
                        "(업종코드 : 4487)로 입찰참가자격으로 등록한 자."
                    )

                # 작성 방법 설명은 검색 텍스트에서 분리
                transcription_note = ""
                if bid_no == "R26BK01308694":
                    note = (
                        "(PDF 글자층이 깨져 있어 화면을 보고 옮겨 적음 "
                        "— 코드 대조 불가)"
                    )
                    if note in evidence:
                        evidence = evidence.replace(note, "").strip()
                        transcription_note = note

                # 원문 조건과 회사에 대한 판단을 분리
                if bid_no == "R26BK01300553":
                    record["다른 신호(지역제한 등)"] = (
                        "지역제한: 수도권(서울·인천·경기)"
                    )
                reasons = []

                if not evidence:
                    reasons.append("근거 문장 빈칸")

                leak_meta = None
                try:
                    leak_meta = prepare_leak_metadata(
                        record["posted_at"],
                        record[spec["known_at"]],
                        record["business_group_id"],
                    )
                    if leak_meta.get("leak_fields_missing", False):
                        reasons.append("날짜 또는 사업그룹 누락")
                except (ValueError, TypeError) as error:
                    reasons.append(f"날짜·사업그룹 처리 오류: {error}")

                # 이번 초기 데이터에서는 근거·필수값 부족 행을 보류
                if reasons:
                    held.append({
                        "bid_no": bid_no,
                        "sheet": sheet_name,
                        "row": row_number,
                        "reasons": reasons,
                    })
                    counts[sheet_name]["보류"] += 1
                    continue

                title = clean(record.get(spec["title"]))

                # 명시한 열만 사용: 결과·메모·선정 이유는 읽어 넣지 않음
                text_parts = []
                if title:
                    text_parts.append(f"공고명: {title}")

                for column in spec["conditions"]:
                    value = clean(record.get(column))
                    if value:
                        text_parts.append(f"{column}: {value}")

                text_parts.append(f"자격 근거: {evidence}")

                evidence_file = (
                    clean(record.get(spec["file"]))
                    if spec["file"]
                    else ""
                )

                documents.append({
                    "id": f"R3:{sheet_name}:{row_number}:{bid_no}",
                    "text": "\n".join(text_parts),
                    "metadata": {
                        **leak_meta,
                        "source": "R3",
                        "bid_no": bid_no,
                        "title": title,
                        "agency": clean(record.get("수요기관")),
                        "source_workbook": INPUT_FILE.name,
                        "source_sheet": sheet_name,
                        "source_row": row_number,
                        "evidence_column": spec["evidence"],
                        "evidence_location": clean(
                            record.get("[이유] 근거 위치")
                        ),
                        "evidence_file": evidence_file,
                        "source_reference": clean(record.get("출처")),
                    },
                    # 검색 텍스트와 분리하여 보관
                    "reference": {
                        "past_judgment": clean(
                            record.get(spec["judgment"])
                        ),
                        "past_signal": clean(record.get(spec["signal"])),
                    },
                })
                document = documents[-1]

                # 요약인 자료를 원문 직접 인용과 구분
                if "(원문 문장 없음)" in evidence:
                    document["metadata"]["content_type"] = (
                        "검토 요약·화면정보"
                    )
                else:
                    document["metadata"]["content_type"] = (
                        "근거 문장 — 원문 대조 상태 별도"
                    )

                if transcription_note:
                    document["reference"]["transcription_note"] = (
                        transcription_note
                    )

                if bid_no == "R26BK01300553":
                    document["reference"]["company_assessment_note"] = (
                        "원본 다른 신호의 회사 판단: "
                        "LG CNS 해당 — 제한 아님. 검색 텍스트에서는 제외."
                    )

                # 업로드된 PDF와 직접 대조한 자료
                if bid_no == "R26BK01313224":
                    document["metadata"].update({
                        "bid_ord": "000",
                        "evidence_file": (
                            "000/입찰공고서_국가_4487_조평오프_"
                            "정량_정성_차등3_필수.pdf"
                        ),
                        "evidence_location": (
                            "PDF 4쪽(인쇄 3쪽), "
                            "2. 입찰참가자격 2-1"
                        ),
                        "content_type": "원문 발췌",
                        "evidence_verified": True,
                    })
                counts[sheet_name]["생성"] += 1

    finally:
        wb.close()

    # 같은 실행에서 ID가 겹치면 저장 전에 중단
    ids = [document["id"] for document in documents]
    if len(ids) != len(set(ids)):
        raise ValueError("검색 문서 ID가 중복되었습니다.")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    documents_path = OUTPUT_DIR / "r3_documents.json"
    held_path = OUTPUT_DIR / "r3_held_rows.json"

    documents_path.write_text(
        json.dumps(documents, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    held_path.write_text(
        json.dumps(held, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    for sheet_name, result in counts.items():
        print(f"\n{sheet_name}")
        print(f"  생성: {result['생성']}건")
        print(f"  보류: {result['보류']}건")

    print(f"\n검색용 데이터: {len(documents)}건")
    print(f"보류 목록: {len(held)}건")
    print(f"저장: {documents_path}")
    print(f"저장: {held_path}")

    # 각 시트에서 한 건씩 출력해 내용 확인
    for spec in SHEETS:
        sample = next(
            (
                doc for doc in documents
                if doc["metadata"]["source_sheet"] == spec["name"]
            ),
            None,
        )
        if sample:
            print(f"\n=== 미리보기: {spec['name']} ===")
            print(json.dumps(sample, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()