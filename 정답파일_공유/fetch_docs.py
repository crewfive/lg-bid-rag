"""
공고 문서 일괄 받기 (정답 늘리기용)

하는 일
  1. 정답후보_목록.xlsx 의 "다운로드_목록" 시트에서 공고번호를 읽는다.
  2. 공고번호마다 나라장터 OpenAPI(입찰공고정보)를 조회해서
     차수(000, 001 ...)별로 공고 정보와 첨부파일 목록을 얻는다.
  3. 첨부파일(최대 10개)을 차수별 폴더에 내려받는다.
       공고문서/<공고번호>/<차수>/<원래 파일명>
  4. 공고목록.csv 에 공고 정보(게시일, 금액, 계약방법)와
     차수별 첨부파일 이름, 받기 결과를 적는다.

차수를 나눠 저장하는 이유
  "공고가 올라온 시점에 붙어 있던 문서만 쓴다"는 원칙을 지키려면,
  처음 공고(000)와 정정 공고(001)에 각각 어떤 문서가 붙었는지 알아야 한다.
  (예: 해양AI 처음 공고 R26BK01407824)

실행 방법
  cd C:\\lgbid\\정답작업
  py -3.12 fetch_docs.py 정답후보_목록.xlsx

  - 키는 C:\\lgbid\\lg-bid-automation-main\\.env 의 G2B_API_KEY 를 읽는다. 키를 코드에 적지 않는다.
  - 중간에 끊겨도 다시 실행하면 이미 받은 파일은 건너뛴다.
  - 결과 폴더(공고문서)와 공고목록.csv 는 C:\\lgbid\\정답작업 에 생긴다.
    팀 저장소 폴더 밖이라 GitHub에 실수로 올라가지 않는다.
"""

import csv
import os
import re
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from openpyxl import load_workbook

# 키는 팀 저장소의 .env 에서 읽는다(이 폴더에 .env 가 있으면 그것을 먼저 쓴다).
load_dotenv(Path(".env"))
load_dotenv(Path(__file__).resolve().parent.parent / "lg-bid-automation-main" / ".env")
KEY = os.getenv("G2B_API_KEY")

API = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService/getBidPblancListInfoServc"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://www.g2b.go.kr/",
}
OUT_DIR = Path("공고문서")
LIST_CSV = Path("공고목록.csv")
API_WAIT = 0.3       # API 호출 사이 쉬는 시간(초)
FILE_WAIT = 0.5      # 파일 받기 사이 쉬는 시간(초)


def read_bid_numbers(xlsx_path: str) -> list[str]:
    """다운로드_목록 시트 A열의 공고번호를 순서대로 읽는다(중복 제거)."""
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb["다운로드_목록"]
    numbers = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        no = str(row[0] or "").strip()
        if no and no not in numbers:
            numbers.append(no)
    return numbers


def query_notice(bid_no: str) -> list[dict]:
    """공고번호 하나의 모든 차수 정보를 돌려준다. 실패하면 빈 목록."""
    params = {
        "ServiceKey": KEY,
        "pageNo": 1,
        "numOfRows": 100,
        "type": "json",
        "inqryDiv": "2",
        "bidNtceNo": bid_no,
    }
    response = requests.get(API, params=params, timeout=30)
    response.raise_for_status()
    items = response.json().get("response", {}).get("body", {}).get("items", []) or []
    if isinstance(items, dict):
        items = [items]
    items = [i for i in items if str(i.get("bidNtceNo", "")).strip() == bid_no]
    items.sort(key=lambda i: str(i.get("bidNtceOrd", "000")))
    return items


def kind_of(file_name: str) -> str:
    """팀 코드(agent/sources/documents.py)와 같은 기준으로 문서 종류를 나눈다."""
    if any(k in file_name for k in ("제안요청서", "RFP", "과업지시서", "과업내용서")):
        return "제안요청서"
    if any(k in file_name for k in ("공고서", "공고문", "입찰공고")):
        return "공고서"
    return "기타"


def safe_name(name: str) -> str:
    """윈도우에서 파일 이름으로 쓸 수 없는 글자를 바꾼다."""
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip()


def download(url: str, path: Path) -> str:
    if path.exists() and path.stat().st_size > 0:
        return "이미 있음"
    response = requests.get(url, headers=HEADERS, timeout=60)
    response.raise_for_status()
    path.write_bytes(response.content)
    time.sleep(FILE_WAIT)
    return "받음"


def main():
    if not KEY:
        sys.exit("G2B_API_KEY가 .env에 없습니다. 팀 저장소 폴더에서 실행했는지 확인하세요.")
    if len(sys.argv) < 2:
        sys.exit("사용법: py -3.12 fetch_docs.py 정답후보_목록.xlsx")

    numbers = read_bid_numbers(sys.argv[1])
    print(f"공고번호 {len(numbers)}개를 처리합니다.")

    rows = []
    for index, bid_no in enumerate(numbers, 1):
        try:
            items = query_notice(bid_no)
        except Exception as error:
            print(f"[{index}/{len(numbers)}] {bid_no} 조회 실패: {error}")
            rows.append({"공고번호": bid_no, "결과": f"조회 실패: {error}"})
            continue
        time.sleep(API_WAIT)

        if not items:
            print(f"[{index}/{len(numbers)}] {bid_no} 조회 결과 없음")
            rows.append({"공고번호": bid_no, "결과": "조회 결과 없음"})
            continue

        for item in items:
            order = str(item.get("bidNtceOrd", "000"))
            folder = OUT_DIR / bid_no / order
            folder.mkdir(parents=True, exist_ok=True)
            files, results = [], []
            for n in range(1, 11):
                name = (item.get(f"ntceSpecFileNm{n}") or "").strip()
                url = (item.get(f"ntceSpecDocUrl{n}") or "").strip()
                if not name or not url:
                    continue
                files.append(f"[{kind_of(name)}] {name}")
                try:
                    results.append(download(url, folder / safe_name(name)))
                except Exception as error:
                    results.append(f"실패({error})")
            rows.append({
                "공고번호": bid_no,
                "차수": order,
                "공고명": item.get("bidNtceNm", ""),
                "수요기관": item.get("dminsttNm", ""),
                "공고기관": item.get("ntceInsttNm", ""),
                "게시일시": item.get("bidNtceDt", ""),
                "공고종류": item.get("ntceKindNm", ""),
                "계약체결방법": item.get("cntrctCnclsMthdNm", ""),
                "추정가격": item.get("presmptPrce", ""),
                "배정예산": item.get("asignBdgtAmt", ""),
                "첨부 수": len(files),
                "공고서 있음": "예" if any(f.startswith("[공고서]") for f in files) else "아니오",
                "제안요청서 있음": "예" if any(f.startswith("[제안요청서]") for f in files) else "아니오",
                "첨부파일": " / ".join(files),
                "결과": ", ".join(results) if results else "첨부 없음",
            })
            print(f"[{index}/{len(numbers)}] {bid_no}-{order} 첨부 {len(files)}개 {', '.join(results)}")

    columns = ["공고번호", "차수", "공고명", "수요기관", "공고기관", "게시일시", "공고종류",
               "계약체결방법", "추정가격", "배정예산", "첨부 수", "공고서 있음", "제안요청서 있음",
               "첨부파일", "결과"]
    with LIST_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in columns})
    print(f"끝. {LIST_CSV} 와 {OUT_DIR} 폴더를 확인하세요.")


if __name__ == "__main__":
    main()
