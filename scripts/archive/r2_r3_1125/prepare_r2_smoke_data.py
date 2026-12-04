from rag.paths import data_path
import json
import re
from pathlib import Path

from openpyxl import load_workbook
from rag.common import prepare_leak_metadata

ROOT = Path(__file__).resolve().parents[3]  # 저장소 루트
OUTPUT_DIR = data_path('processed')
SUMMARY_FILE = OUTPUT_DIR / "r2_candidate_task_summaries.md"
COMMON_FILE = ROOT / "정답파일_공유/공통필드_초안.xlsx"

OUTPUT_FILE = OUTPUT_DIR / "r2_smoke_documents.json"
HELD_FILE = OUTPUT_DIR / "r2_smoke_held.json"

# 기존에 원문에서 확인한 과거 GPU 사업 요약
gpu_document = {
    "bid_no": "R25BK00727391",
    "title": "AI연구용컴퓨팅지원프로젝트 GPU 공급 및 유지보수",
    "summary": (
        "국내 산학연의 대규모 AI 연구를 지원하기 위해 국내에 위치한 "
        "GPU 클라우드 자원을 공급하고 유지보수한다. "
        "H100 GPU 최소 200장과 12PF 규모의 자원을 제공하고, "
        "연구자별 고정 자원 할당과 CPU·메모리·네트워크·스토리지 환경을 구성한다. "
        "개발환경과 프레임워크 설치, 원격 접속, 사용자 인증 및 자원 사용 모니터링을 지원한다. "
        "장애 대응, 기술지원, 이용자 교육, 백업 및 인수인계를 수행하고 "
        "월간 이용·운영 보고와 최종보고서 및 이용 안내 자료를 제출한다."
    ),
    "source_file": (
        "공고문서/R25BK00727391/000/"
        "입찰 25-024호 제안요청서.hwp"
    ),
    "evidence_location": "Ⅰ 사업개요 / Ⅱ 과업 요구사항 및 보고·산출물",
}


def read_comparison_summaries(path):
    """작성된 MD에서 비교 후보 3건의 검색용 요약만 읽는다."""
    text = path.read_text(encoding="utf-8-sig")
    documents = []

    for section in re.split(r"(?m)^## ", text):
        if not re.match(r"\d+\.\s", section):
            continue

        title = section.splitlines()[0]
        title = re.sub(r"^\d+\.\s*", "", title).strip()

        def get_field(label):
            match = re.search(
                rf"(?m)^- {re.escape(label)}:\s*(.+)$",
                section,
            )
            if not match:
                raise ValueError(f"{title}: '{label}'을 찾을 수 없습니다.")
            return match.group(1).strip()

        summary_match = re.search(
            r"### 검색용 과업 요약\s*\n(.*?)(?=\n- 주요 결과물:|\Z)",
            section,
            flags=re.S,
        )
        if not summary_match:
            raise ValueError(f"{title}: 검색용 과업 요약을 찾을 수 없습니다.")

        documents.append({
            "bid_no": get_field("공고번호"),
            "title": title,
            "summary": summary_match.group(1).strip(),
            "source_file": get_field("원문"),
            "evidence_location": get_field("근거 위치"),
        })

    if len(documents) != 3:
        raise ValueError(
            f"비교 후보가 3건이어야 합니다. 현재 {len(documents)}건입니다."
        )

    return documents


def read_common_fields(path):
    """결과 시점 자료를 제외하고 공통필드 행을 읽는다."""
    wb = load_workbook(path, read_only=True, data_only=True)
    records = {}

    try:
        ws = wb["공통필드"]
        rows = ws.iter_rows(values_only=True)
        headers = [str(v).strip() if v is not None else "" for v in next(rows)]

        for row_number, row in enumerate(rows, start=2):
            record = dict(zip(headers, row))
            bid_no = str(record.get("공고번호") or "").strip()
            source = str(record.get("자료") or "").strip()

            if not bid_no:
                continue

            # 입찰 결과가 알려진 날짜를 RFP 과업 자료의 날짜로 쓰지 않는다.
            if source.startswith("기준표 결과"):
                continue

            record["_row"] = row_number
            records.setdefault(bid_no, []).append(record)
    finally:
        wb.close()

    return records


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    source_documents = [
        gpu_document,
        *read_comparison_summaries(SUMMARY_FILE),
    ]
    common_records = read_common_fields(COMMON_FILE)

    documents = []
    held = []

    for item in source_documents:
        bid_no = item["bid_no"]

        try:
            matches = common_records.get(bid_no, [])
            if not matches:
                raise ValueError("공통필드에 해당 공고번호가 없습니다.")

            normalized = []

            for record in matches:
                meta = prepare_leak_metadata(
                    record.get("posted_at"),
                    record.get("known_at"),
                    record.get("business_group_id"),
                )
                if meta["leak_fields_missing"]:
                    raise ValueError(
                        f"공통필드 {record['_row']}행의 날짜·사업그룹이 누락됐습니다."
                    )

                normalized.append((record, meta))

            distinct_values = {
                (
                    meta["posted_at"],
                    meta["known_at"],
                    meta["business_group_id"],
                )
                for _, meta in normalized
            }

            if len(distinct_values) != 1:
                raise ValueError(
                    f"공통필드에 서로 다른 날짜·사업그룹이 있습니다: "
                    f"{sorted(distinct_values)}"
                )

            record, meta = normalized[0]

            # 이번에 읽은 원문이 실제로 000 폴더에 있는지 경로에서 확인
            path_parts = Path(item["source_file"]).parts
            if "000" not in path_parts:
                raise ValueError("원문 경로에서 차수 000을 확인하지 못했습니다.")

            meta.update({
                "source": "R2",
                "bid_no": bid_no,
                "bid_ord": "000",
                "bid_ord_basis": "ZIP 원문 폴더 경로",
                "title": item["title"],
                "agency": str(record.get("기관") or "").strip(),
                "source_file": item["source_file"],
                "evidence_location": item["evidence_location"],
                "content_type": "원문 기반 과업 요약",
                "common_field_rows": ",".join(
                    str(r["_row"]) for r, _ in normalized
                ),
                "known_at_basis": "공통필드_초안.xlsx의 기존 값",
                "rfp_publication_time_verified": False,
            })

            documents.append({
                "id": f"R2:{bid_no}:000:task_summary",
                "text": (
                    f"공고명: {item['title']}\n"
                    f"과업 요약: {item['summary']}"
                ),
                "metadata": meta,
            })

            print(
                f"[생성] {bid_no} | "
                f"known_at={meta['known_at']} | "
                f"사업그룹={meta['business_group_id']}"
            )

        except (ValueError, KeyError, TypeError) as error:
            held.append({
                "bid_no": bid_no,
                "title": item["title"],
                "reason": str(error),
            })
            print(f"[보류] {bid_no} | {error}")

    OUTPUT_FILE.write_text(
        json.dumps(documents, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    HELD_FILE.write_text(
        json.dumps(held, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"\n검색용 데이터: {len(documents)}건")
    print(f"보류: {len(held)}건")
    print(f"저장: {OUTPUT_FILE}")
    print(f"저장: {HELD_FILE}")
    print("\nRFP 개별 공개 시점은 별도 미확인 상태입니다.")
    print("Chroma 저장이나 API 호출은 하지 않았습니다.")


if __name__ == "__main__":
    main()