"""제안요청정보 파일(rfp_info) 수집과 분석 때 읽기 (R1 7-1, 2026-11-30).

나라장터 공고 상세의 '제안요청정보' 칸은 공개 API에 없어서, 관호 님 수집기(app/services/fetch_rfp.py, 원본 그대로
옮김)로 따로 받는다. 설정 INCLUDE_RFP_INFO=1일 때만 수집하고 분석에 넣는다.

수집 (별도 명령, 서버 요청 안에서 돌리지 않는다: Playwright 동기 API라 비동기 서버 안에서 못 쓰고, 공고당 수 초 걸린다)
    python -m app.services.rfp_info --begin 202611010000 --end 202611072359
    python -m app.services.rfp_info --bid R26BK01407824
  - 규칙 필터를 통과했고 첨부 1~10에 제안요청서가 없는 공고만 받는다.
  - 결과: {RFP_INFO_DIR}/{공고번호}/000/{파일}, {RFP_INFO_DIR}/{공고번호}/fetch_rfp_result.csv (수집기 결과 표 그대로)
  - 결과 표가 이미 있는 공고는 건너뛴다. --retry-failed면 받은 파일이 하나도 없는 공고만 다시 받는다.

분석 때 (load_rfp_info)
  - 상태가 받음·받음(대체)인 행만 쓴다. file_id는 받은 순서대로 rfp_info, rfp_info_2, … (모드와 상관없이 고정)
  - 평가 모드: 나라장터 등록일(날짜)이 분석 차수 게시일보다 뒤인 파일은 뺀다(당일은 포함). 등록일시가 없으면 판단할 수
    없으므로 뺀다. 뺀 파일은 로그에 공고번호·파일명·등록일·분석 차수 게시일로 남긴다. 운영 모드는 빼지 않는다.
  - '받음' 상태 파일이 하나라도 들어가면 이전 공고 제안요청서(prev_rfp)는 가져오지 않는다(needs_previous_rfp).
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import re
import sys
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
RESULT_FILE = "fetch_rfp_result.csv"
RECEIVED = ("받음", "받음(대체)")


def rfp_info_dir() -> Path:
    """수집 결과 위치. 환경변수 RFP_INFO_DIR, 없으면 레포의 data/rfp_info."""
    return Path(os.environ.get("RFP_INFO_DIR") or ROOT / "data" / "rfp_info").resolve()


def _enabled() -> bool:
    from agent.config import get_settings

    return get_settings().include_rfp_info


def _yyyymmdd(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y%m%d")
    digits = re.sub(r"\D", "", str(value))
    return digits[:8] if len(digits) >= 8 else ""


def result_path(bid_no: str) -> Path:
    return rfp_info_dir() / bid_no / RESULT_FILE


def read_results(bid_no: str) -> list[dict]:
    path = result_path(bid_no)
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write_results(bid_no: str, rows: list[dict]) -> None:
    from app.services.fetch_rfp import RESULT_COLUMNS

    path = result_path(bid_no)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RESULT_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- 수집

def collection_targets(prepared_notices) -> list:
    """규칙 필터를 통과했고 첨부 1~10에 제안요청서가 없는 공고."""
    from app.services.document_history import find_document

    return [p for p in prepared_notices if p.filter.decision == "pass" and find_document(p.notice, "rfp") is None]


def collect(prepared_notices, *, retry_failed: bool = False, fetcher_factory=None) -> dict:
    """대상 공고마다 RfpFetcher.fetch(공고번호, posted_at=000차수 게시일)를 부르고 결과 표를 남긴다.
    INCLUDE_RFP_INFO가 꺼져 있으면 아무것도 하지 않는다. 반환: {"fetched": [공고번호], "skipped": [공고번호]}"""
    out = {"fetched": [], "skipped": []}
    if not _enabled():
        log.info("INCLUDE_RFP_INFO가 꺼져 있어 제안요청정보를 수집하지 않음")
        return out
    todo = []
    for p in collection_targets(prepared_notices):
        bid = p.notice.bid_no
        prev = read_results(bid)
        if prev and not (retry_failed and not any(r.get("상태") in RECEIVED for r in prev)):
            out["skipped"].append(bid)
            continue
        todo.append(p)
    if not todo:
        return out
    if fetcher_factory is None:
        from app.services.fetch_rfp import RfpFetcher as fetcher_factory  # noqa: N813
    with fetcher_factory(out_dir=str(rfp_info_dir())) as f:
        for p in todo:
            n = p.notice
            # posted_at은 수집기의 '게시일 대비' 메모용. 000차수일 때만 그 게시일을 넣고, 아니면 생략(수집에는 영향 없음)
            posted = _yyyymmdd(n.notice_date) if (n.bid_order or "000") == "000" else None
            rows = f.fetch(n.bid_no, posted_at=posted or None)
            _write_results(n.bid_no, rows)
            out["fetched"].append(n.bid_no)
            log.info("[%s] 제안요청정보 수집: %s", n.bid_no, ", ".join(f"{r.get('상태')} {r.get('파일명') or r.get('사유')}" for r in rows))
    return out


# ---------------------------------------------------------------- 분석 때 읽기

def load_rfp_info(bid_no: str, mode, analysis_posted_at) -> list[dict]:
    """build_analyze_request의 rfp_info 목록. [{file_id, name, url(file://), status, registered_at}]
    mode: contracts Mode 또는 "EVALUATION"/"OPERATION". analysis_posted_at: 분석 차수 게시일(문자열·datetime)."""
    if not _enabled():
        return []
    mode = getattr(mode, "value", mode)
    posted = _yyyymmdd(analysis_posted_at)
    out, n = [], 0
    for r in read_results(bid_no):
        if r.get("상태") not in RECEIVED:
            continue
        path = Path(r.get("저장 위치") or "")
        if not path.is_file():
            log.warning("[%s] 제안요청정보 파일이 없어 넣지 않음: %s", bid_no, r.get("저장 위치"))
            continue
        n += 1
        file_id = "rfp_info" if n == 1 else f"rfp_info_{n}"  # 모드와 상관없이 같은 파일은 같은 file_id
        reg = _yyyymmdd(r.get("나라장터 등록일시"))
        if mode == "EVALUATION" and (not reg or not posted or reg > posted):
            log.info("[%s] 평가 모드: 분석 차수 게시일 이후 등록된 제안요청정보 제외 | 파일 %s | 등록일 %s | 분석 차수 게시일 %s",
                     bid_no, r.get("파일명"), reg or "(없음)", posted or "(없음)")
            continue
        out.append({"file_id": file_id, "name": r.get("파일명") or path.name, "url": path.as_uri(),
                    "status": r.get("상태"), "registered_at": r.get("나라장터 등록일시", "")})
    return out


def needs_previous_rfp(notice, rfp_info: list[dict]) -> bool:
    """이전 공고 제안요청서(prev_rfp)를 찾아야 하는지. 첨부 1~10에 제안요청서가 없고, 들어간 rfp_info 중 '받음'이 없을 때만.
    받음(대체)만 있거나 rfp_info가 없으면 원본대로 찾는다."""
    from app.services.document_history import find_document

    if find_document(notice, "rfp") is not None:
        return False
    return not any(x.get("status") == "받음" for x in rfp_info)


# ---------------------------------------------------------------- 명령

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="제안요청정보 수집 (INCLUDE_RFP_INFO=1일 때만)")
    ap.add_argument("--begin", help="공고 게시 시작 YYYYMMDDHHMM")
    ap.add_argument("--end", help="공고 게시 끝 YYYYMMDDHHMM")
    ap.add_argument("--rows", type=int, default=100, help="조회할 공고 수(한 쪽)")
    ap.add_argument("--bid", action="append", default=[], help="공고번호 (여러 번 줄 수 있음)")
    ap.add_argument("--retry-failed", action="store_true", help="받은 파일이 없는 공고만 다시 받기")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if not _enabled():
        print("INCLUDE_RFP_INFO=1이 아니어서 수집하지 않습니다.")
        return 0
    from app.services.collector import collect_real_notice_by_bid_no, collect_real_notice_models
    from app.services.pipeline import prepare_real_notice

    notices = [x for x in (collect_real_notice_by_bid_no(b) for b in a.bid) if x is not None]
    if a.begin and a.end:
        notices += collect_real_notice_models(begin_dt=a.begin, end_dt=a.end, num_of_rows=a.rows)
    if not notices:
        ap.error("--bid 또는 --begin/--end로 공고를 주세요.")
    res = collect([prepare_real_notice(n) for n in notices], retry_failed=a.retry_failed)
    print(f"수집 {len(res['fetched'])}건, 이미 있음 {len(res['skipped'])}건 → {rfp_info_dir()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
