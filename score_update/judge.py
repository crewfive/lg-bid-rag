"""기준 판정: 운영 agent/flow/criteria_rules.judge_by_rules를 그대로 부른다(새 정의를 만들지 않는다).

판정할 수 없는 기준(금액·세부품명이 없음)은 None. 점수 계산에서는 운영처럼 '충족 아님'으로 본다.
"""

from __future__ import annotations

from datetime import datetime

from agent.flow.criteria_rules import judge_by_rules
from agent.flow.score import CRITERION_RULES
from contracts.schemas import CriterionResult, Notice, NoticeKind, NoticeType

CRITERIA = list(CRITERION_RULES)


def notice_of(case: dict) -> Notice:
    f = case.get("fields") or {}
    posted = f.get("posted_at") or case["opened_at"]
    return Notice(
        bid_no=case["bid_no"], bid_ord=case["bid_ord"], name=case["name"], org=case["org"],
        notice_kind=list(NoticeKind)[0], notice_type=list(NoticeType)[0],
        amount=f.get("amount"), vat=f.get("vat"), item_name=f.get("item_name"), item_category=f.get("item_category"),
        posted_at=datetime.strptime(str(posted), "%Y%m%d"),
    )


def judgments(case: dict) -> dict[str, bool | None]:
    """기준 이름 → 충족(True)/미충족(False)/판정 못 함(None)."""
    got = judge_by_rules(notice_of(case), None)
    return {c: (got[c].result is CriterionResult.MET) if c in got else None for c in CRITERIA}
