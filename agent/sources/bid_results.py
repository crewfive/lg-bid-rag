"""개찰결과 공급자. POC는 기준표 '경과' 칸으로 만든 fixture, 운영 시 나라장터 개찰결과 OpenAPI로 교체."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from agent.config import get_settings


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
        if rows is not None:
            self._rows = rows
            return
        path = path or get_settings().dummy_data_dir / "bid_results.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self._rows = [BidResult.model_validate(r) for r in data]

    def search(
        self, *, before: date, org: str | None = None, keywords: list[str] | None = None
    ) -> list[BidResult]:
        out = [r for r in self._rows if r.posted_at < before]
        if org:
            out = [r for r in out if r.org == org]
        if keywords:
            out = [r for r in out if any(k in r.name for k in keywords)]
        return out
