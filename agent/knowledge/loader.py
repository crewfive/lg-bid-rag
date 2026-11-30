"""docs/자료조사의 xlsx를 그대로 읽는다. 사람이 엑셀을 고치면 다음 실행부터 반영된다."""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import openpyxl

from agent.config import get_settings
from agent.knowledge.models import (
    EligibilityCase,
    EligibilitySignal,
    FitnessCriterion,
    Knowledge,
    ProjectCase,
)

_HISTORY_NOTICE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(R\d{2}BK\d{8})")


def _rows(ws):
    for row in ws.iter_rows(values_only=True):
        if any(c is not None for c in row):
            yield ["" if c is None else str(c).strip() for c in row]


def _numbered(rows, after: str) -> list[str]:
    """'판단할 때 주의' / 'Agent가 지킬 것' 아래의 1, 2, 3… 줄을 뽑는다."""
    out, on = [], False
    for r in rows:
        if r[0] == after:
            on = True
            continue
        if on:
            if r[0].isdigit():
                out.append(r[1])
            else:
                break
    return out


def _load_eligibility(path: Path):
    wb = openpyxl.load_workbook(path, data_only=True)
    rule_rows = list(_rows(wb["자격 규칙"]))
    signals = [
        EligibilitySignal(
            group=r[0], code=r[1], signal=r[2], example=r[3], cases_2026=r[4],
            case_count=int(float(r[5] or 0)),
        )
        for r in rule_rows[1:]
        if re.fullmatch(r"(가능|불가|보류)-\d", r[1])
    ]
    cautions = _numbered(rule_rows, "판단할 때 주의")

    cases = []
    for r in list(_rows(wb["자격 사례"]))[1:]:
        if not r[0].isdigit():
            continue
        cases.append(
            EligibilityCase(
                biz_seq=int(r[0]), name=r[1], bid_no=r[2], is_reissue=r[3] == "재공고",
                org=r[4], amount_eok=float(r[5]), info_project=r[6], sme_product=r[7],
                screen_large_company=r[8], verdict=r[9],
                signal_codes=[s.strip() for s in r[10].split(",") if s.strip()],
                evidence_location=r[11], evidence_text=r[12],
            )
        )
    return signals, cautions, cases


def _load_criteria(path: Path):
    wb = openpyxl.load_workbook(path, data_only=True)
    crit_rows = list(_rows(wb["적합도 기준"]))
    criteria = []
    for r in crit_rows[1:]:
        if r[0] == "Agent가 지킬 것":
            break
        criteria.append(
            FitnessCriterion(
                criterion_id=f"C{len(criteria) + 1}", name=r[0], bid_ratio=r[1],
                no_bid_ratio=r[2], how_to_use=r[3], few_samples="사례 적음" in r[3],
            )
        )
    rules = _numbered(crit_rows, "Agent가 지킬 것")

    projects = []
    for r in list(_rows(wb["사업 사례"]))[1:]:
        notices = _HISTORY_NOTICE.findall(r[8])
        yn = lambda v: v == "Y"  # noqa: E731
        projects.append(
            ProjectCase(
                name=r[0], org=r[1], item=r[2], amount_eok=float(r[3]), domains_label=r[4],
                lg_result=r[5], win_method=r[6], final_winner=r[7], history=r[8],
                lg_bid=yn(r[9]), judicial=yn(r[10]), ai=yn(r[11]), isp=yn(r[12]), non_sw=yn(r[13]),
                bid_nos=[n for _, n in notices],
                first_posted=date.fromisoformat(notices[0][0]) if notices else None,
            )
        )
    return criteria, rules, projects


def load_knowledge(eligibility_xlsx: Path, criteria_xlsx: Path) -> Knowledge:
    signals, cautions, cases = _load_eligibility(eligibility_xlsx)
    criteria, rules, projects = _load_criteria(criteria_xlsx)
    return Knowledge(
        signals=signals, eligibility_cautions=cautions, eligibility_cases=cases,
        criteria=criteria, fitness_rules=rules, project_cases=projects,
    )


@lru_cache(maxsize=1)
def get_knowledge() -> Knowledge:
    s = get_settings()
    return load_knowledge(s.eligibility_xlsx, s.criteria_xlsx)
