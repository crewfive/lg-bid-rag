"""사례 누출 방지. 규칙은 rag/common/leakage.py 하나를 쓴다(R2·R3 검색과 같은 규칙).

- 평가 모드: 같은 business_group_id 전부 제외 + known_at < 대상 posted_at + 누출 방지 필드가 빠진 사례 제외
- 운영 모드: known_at < 대상 posted_at만. 날짜를 모르는 사례는 남긴다.

사례별 posted_at·known_at·business_group_id는 data/leak_fields.csv에서 공고번호로 찾는다.
(정답파일_공유/공통필드_초안.xlsx의 누출 방지 칸만 옮긴 것. 정답 칸은 옮기지 않는다.)
- notice 줄: 자격 판정 사례(known_at = 게시일, 공고 문서로만 판정)
- result 줄: 기준표 사업 사례(known_at = 마지막 공고 개찰일, LG 결과가 들어 있어서)
"""

from __future__ import annotations

import csv
import logging
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from agent.config import get_settings
from agent.knowledge.models import EligibilityCase, ProjectCase
from agent.sources.bid_results import BidResult
from contracts.schemas import Mode
from rag.common import build_predicate, prepare_leak_metadata, to_yyyymmdd

log = logging.getLogger(__name__)
_NONE = prepare_leak_metadata(None, None, None)  # 표에 없는 사례: 평가 모드에서 빠지고 운영 모드에서는 날짜 미확인


@lru_cache(maxsize=1)
def leak_fields(path: Path | None = None) -> dict[tuple[str, str], dict]:
    """(공고번호, notice|result) → rag/common 누출 방지 metadata."""
    path = path or get_settings().leak_fields_csv
    with path.open(encoding="utf-8", newline="") as f:
        return {(r["bid_no"], r["row_kind"]): prepare_leak_metadata(r["posted_at"] or None, r["known_at"] or None,
                                                                     r["business_group_id"] or None)
                for r in csv.DictReader(f)}


def target_filters(*, mode: Mode, bid_no: str, posted_at: datetime) -> dict:
    """대상 공고의 공통 filters(mode, target_posted_at, target_business_group_id). R2·R3 검색에도 같은 값을 쓴다."""
    fields = leak_fields()
    meta = fields.get((bid_no, "notice")) or fields.get((bid_no, "result"))
    group = meta["business_group_id"] if meta and meta["business_group_id"] else None
    if mode is Mode.EVALUATION and group is None:
        # shortcut: 표에 없는 대상은 사업 그룹을 모른다 → 날짜 조건만 걸린다. 새 공고를 평가할 때 표에 줄을 더한다
        log.warning("[%s] 누출 방지 표에 사업 그룹 없음 → 날짜 조건만 적용", bid_no)
        group = f"미등록:{bid_no}"
    out = {"mode": mode.value, "target_posted_at": to_yyyymmdd(posted_at)}
    if group is not None:
        out["target_business_group_id"] = group
    return out


def filter_eligibility_cases(
    cases: list[EligibilityCase], *, mode: Mode, bid_no: str, posted_at: datetime,
) -> list[EligibilityCase]:
    keep = build_predicate(target_filters(mode=mode, bid_no=bid_no, posted_at=posted_at), source="R3")
    fields = leak_fields()
    return [c for c in cases if keep(fields.get((c.bid_no, "notice"), _NONE))]


def filter_bid_results(
    results: list[BidResult], *, mode: Mode, bid_no: str, posted_at: datetime,
) -> list[BidResult]:
    """개찰결과 누출 방지. known_at = 개찰일(없으면 게시일), 사업 그룹은 누출 방지 표에서 찾는다.
    평가 모드는 표에 없는 공고(그룹 모름)를 빼고, 운영 모드는 날짜 조건만 본다."""
    keep = build_predicate(target_filters(mode=mode, bid_no=bid_no, posted_at=posted_at), source="R2")
    fields = leak_fields()

    def meta(r: BidResult) -> dict:
        f = fields.get((r.bid_no, "notice")) or fields.get((r.bid_no, "result"))
        known = to_yyyymmdd(r.opened_at or r.posted_at)
        return {**f, "known_at": known} if f else {**_NONE, "known_at": known}

    return [r for r in results if keep(meta(r))]


def filter_project_cases(
    cases: list[ProjectCase], *, mode: Mode, bid_no: str, posted_at: datetime,
) -> list[ProjectCase]:
    keep = build_predicate(target_filters(mode=mode, bid_no=bid_no, posted_at=posted_at), source="R2")
    fields = leak_fields()

    def meta(p: ProjectCase) -> dict:  # 결과 줄(개찰일) 우선, 마지막 공고부터
        for kind in ("result", "notice"):
            for no in reversed(p.bid_nos):
                if (no, kind) in fields:
                    return fields[(no, kind)]
        return _NONE

    return [p for p in cases if keep(meta(p))]
