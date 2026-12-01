"""개찰결과 공급자. 낙찰정보 OpenAPI 연동 전이라 기본은 "결과 없음"이다(더미 44건 제거, 11-29 결정).
환경변수 BID_RESULTS_XLSX(개찰결과 표)·BID_RESULTS_CSV(응찰 명단)를 주면 그 파일을 쓴다(load_bid_results).

결과가 없으면 유사 공고 매칭은 R2 후보만("미확인" 행) 쓰고, 점수 B·C는 0건이 아니라 '데이터 없음'으로 빠진다."""

from __future__ import annotations

import csv
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field


class BidResultError(RuntimeError):
    """개찰결과 조회 실패 (EXTERNAL_API_ERROR로 변환됨)."""


class Bidder(BaseModel):
    rank: int | None = None
    name: str


class BidResult(BaseModel):
    bid_no: str
    name: str
    org: str
    posted_at: date
    opened_at: date | None = None  # 개찰일 = 결과를 알 수 있는 날(누출 방지 known_at). 없으면 posted_at으로 본다
    contract: str  # 경쟁 / 수의(유찰 후) / 수의시담
    outcome: str  # 낙찰 / 유찰 / 취소 / 미확인
    bidders: list[Bidder] = Field(default_factory=list)
    winner: str | None = None
    amount: int | None = None


class BidResultSource(Protocol):
    def search(
        self, *, before: date, org: str | None = None, keywords: list[str] | None = None
    ) -> list[BidResult]:
        """before(대상 공고 게시일) 이전 공고만 돌려준다."""


US = "엘지씨엔에스"  # 응찰 여부는 이 이름과 정확히 비교한다(aggregate.py) → 읽을 때 표기를 맞춘다
_BIDDER = re.compile(r"^(?:(\d+)위?|위|순위없음)\s+(.+)$")  # "1위 회사", "1 회사", "위 회사", "순위없음 회사"


def _us(name: str | None) -> str | None:
    return US if name and US in name else name


def load_bid_results(xlsx: Path, bidder_csvs: list[Path] = ()) -> list[BidResult]:
    """데이터 담당 개찰결과 표(R2 후보 106건, 나라장터 낙찰정보 API, 12-01) → BidResult.

    표에는 낙찰자만 있고 응찰 업체 명단이 없다(API 한계) → 응찰기록 CSV(11-23)에서 같은 공고번호의 명단을 붙인다.
    표에 수요기관이 없어 CSV 값, 없으면 R2 색인의 agency를 쓴다(명단 없는 건은 대부분 유찰)."""
    from openpyxl import load_workbook

    listed = {}
    for path in bidder_csvs:
        with path.open(encoding="utf-8-sig", newline="") as f:
            listed |= {r["공고번호"]: r for r in csv.DictReader(f)}
    ws = load_workbook(xlsx, read_only=True)["개찰결과 106건"]
    head, *rows = ws.iter_rows(values_only=True)
    rows = [dict(zip(head, r)) for r in rows]
    orgs = {}
    if any(r["공고번호"] not in listed for r in rows):
        from rag.retrieval_config import load_active_documents

        orgs = {d["metadata"]["bid_no"]: d["metadata"]["agency"] for d in load_active_documents("R2")[0]}
    out = []
    for r in rows:
        no, extra = r["공고번호"], listed.get(r["공고번호"])
        bidders = []
        for part in filter(None, (p.strip() for p in (extra or {}).get("응찰업체", "").split(" / "))):
            m = _BIDDER.match(part)
            bidders.append(Bidder(rank=int(m[1]) if m and m[1] else None, name=_us(m[2] if m else part)))
        out.append(BidResult(
            bid_no=no, name=r["공고명"], org=extra["수요기관"] if extra else orgs.get(no, ""),
            posted_at=datetime.strptime(r["게시일"], "%Y%m%d").date(),
            opened_at=datetime.strptime(r["개찰일시"][:10], "%Y-%m-%d").date(),
            contract="미확인", outcome="낙찰" if r["낙찰자"] else r["진행상태"],
            bidders=bidders, winner=_us(r["낙찰자"]), amount=r["낙찰금액(원)"],
        ))
    return out


class FixtureBidResultSource:
    def __init__(self, path: Path | None = None, rows: list[BidResult] | None = None):
        """path·rows가 모두 없으면 빈 공급자(운영 기본값). 테스트는 tests/fixtures/bid_results.json을 넘긴다."""
        if rows is None and path is not None:
            rows = [BidResult.model_validate(r) for r in json.loads(path.read_text(encoding="utf-8"))]
        self._rows = rows or []

    def search(
        self, *, before: date, org: str | None = None, keywords: list[str] | None = None
    ) -> list[BidResult]:
        out = [r for r in self._rows if r.posted_at < before]
        if org:
            out = [r for r in out if r.org == org]
        if keywords:
            out = [r for r in out if any(k in r.name for k in keywords)]
        return out
