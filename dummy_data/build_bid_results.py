"""기준표_2026 '사업 사례'의 '경과 (공고별)' 칸으로 더미 개찰결과(bid_results.json)를 만든다.

실행: uv run python -m dummy_data.build_bid_results
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from agent.knowledge.loader import get_knowledge
from agent.sources.bid_results import Bidder, BidResult

OUT = Path(__file__).parent / "bid_results.json"
_SEG = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(R\d{2}BK\d{8})\s+\[([^\]]+)\]\s*(.*)")
_BIDDER = re.compile(r"(\d+|-)위\s+([^,]+)")

# 기준표에 없는 기관의 가상 과거 공고 (유사하지 않은 후보로 섞음)
EXTRA = [
    BidResult(bid_no="R25BK00900001", name="2025년 해양수산과학기술진흥원 정보시스템 통합 유지관리", org="해양수산과학기술진흥원",
              posted_at=date(2025, 9, 30), contract="경쟁", outcome="낙찰",
              bidders=[Bidder(rank=1, name="에스케이"), Bidder(rank=2, name="대우정보시스템")], winner="에스케이",
              amount=1750000000),
    BidResult(bid_no="R25BK00900002", name="2025년 기상청 날씨누리 유지관리", org="기상청", posted_at=date(2025, 12, 1),
              contract="경쟁", outcome="낙찰", bidders=[Bidder(rank=1, name="쌍용정보통신"), Bidder(rank=2, name="케이티")],
              winner="쌍용정보통신", amount=900000000),
    BidResult(bid_no="R26BK01100001", name="한국특허정보원 특허정보 검색서비스 유지관리", org="한국특허정보원",
              posted_at=date(2026, 1, 15), contract="경쟁", outcome="낙찰",
              bidders=[Bidder(rank=1, name="윕스"), Bidder(rank=2, name="케이티"), Bidder(rank=3, name="삼성에스디에스")],
              winner="윕스", amount=1200000000),
    BidResult(bid_no="R26BK01100002", name="○○시 스마트시티 통합플랫폼 구축", org="○○시", posted_at=date(2026, 2, 2),
              contract="경쟁", outcome="낙찰", bidders=[Bidder(rank=1, name="케이티"), Bidder(rank=2, name="엘지유플러스")],
              winner="케이티", amount=3000000000),
]


def parse_history(name: str, org: str, amount_eok: float, history: str) -> list[BidResult]:
    out = []
    for seg in history.split("→"):
        m = _SEG.search(seg.strip())
        if not m:
            continue
        day, bid_no, contract, rest = m.groups()
        bidders = [
            Bidder(rank=None if r == "-" else int(r), name=n.strip())
            for r, n in _BIDDER.findall(rest)
        ]
        if rest.startswith("유찰"):
            outcome = "유찰"
        elif rest.startswith("취소"):
            outcome = "취소"
        elif bidders:
            outcome = "낙찰"
        else:
            outcome = "미확인"
        winner = next((b.name for b in bidders if b.rank == 1), None) if outcome == "낙찰" else None
        out.append(
            BidResult(
                bid_no=bid_no, name=name, org=org, posted_at=date.fromisoformat(day), contract=contract,
                outcome=outcome, bidders=bidders, winner=winner, amount=int(amount_eok * 100_000_000),
            )
        )
    return out


def build() -> list[BidResult]:
    rows = []
    for p in get_knowledge().project_cases:
        rows += parse_history(p.name, p.org, p.amount_eok, p.history)
    return sorted(rows + EXTRA, key=lambda r: (r.posted_at, r.bid_no))


if __name__ == "__main__":
    rows = build()
    OUT.write_text(
        json.dumps([r.model_dump(mode="json") for r in rows], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"{len(rows)}건 → {OUT}")
