"""개찰결과 공급자. 낙찰정보 OpenAPI 연동 전이라 기본은 "결과 없음"이다(더미 44건 제거, 11-29 결정).

결과가 없으면 유사 공고 매칭은 R2 후보만("미확인" 행) 쓰고, 점수 B·C는 0건이 아니라 '데이터 없음'으로 빠진다."""

from __future__ import annotations

import json
from datetime import date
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
