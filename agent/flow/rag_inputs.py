"""그래프가 넘긴 R2·R3 검색 결과({id, text, score, metadata})를 Agent 입력으로 바꾼다.

검색 결과는 원본 그대로 받는다(변환은 Agent 쪽 몫, R2_R3_연동_재현_안내 4절).
R3 선례는 참고 자료이고 현재 공고 원문 근거를 대체하지 않는다.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import ValidationError

from agent.knowledge.models import EligibilityCase
from agent.sources.bid_results import BidResult


USABLE = {"ready", "partial"}  # 검수·날짜 필터를 통과한 참고 정보 (partial = 적용 범위 등 일부 칸 없음)


def precedent_cases(hits: list[dict]) -> tuple[list[EligibilityCase], list[dict]]:
    """R3 retrieve_for_agent 결과 → 자격 사례. 참고 정보가 검수 통과(ready·partial)이고 판단·신호·근거가 있으면 쓴다.
    화면·사업 정보 6칸이 비어도(새 후보 선례) '미기재'로 쓴다(case_ready는 13칸이 다 있어야 True라 그것만 보면 빠진다).
    못 쓰는 결과(미검수·날짜 미확인·판단 칸 없음)는 (id, reference_status, case_missing_fields)로 돌려준다.
    결과가 있었는데 전부 빠지면 '0건'이 아니라 '입력 자료 미준비'다."""
    cases, skipped = [], []
    for hit in hits:
        meta = hit["metadata"]
        case = None
        if meta.get("case_ready") or meta.get("reference_status") in USABLE:
            try:
                case = EligibilityCase(**{**{k: meta.get(k) for k in EligibilityCase.model_fields}, "case_id": hit["id"]})
            except ValidationError:
                case = None
        if case is not None:
            cases.append(case)
        else:
            skipped.append({"id": hit["id"], "reference_status": meta.get("reference_status"),
                            "case_missing_fields": meta.get("case_missing_fields")})
    return cases, skipped


def _date(value) -> date | None:
    try:
        return datetime.strptime(str(value), "%Y%m%d").date()
    except (TypeError, ValueError):
        return None


def candidate_rows(candidates: list[dict], results: list[BidResult]) -> tuple[list[BidResult], dict[str, str], dict[str, str]]:
    """R2 retrieve_candidates 결과 → 매칭 Agent 후보 (후보 행, 공고번호별 과업 요약, 공고번호 → R2 id).
    개찰결과에 같은 공고가 있으면 그 행(결과·낙찰자 포함)을 쓰고, 없으면 결과 '미확인' 행을 만든다(버리지 않는다).
    같은 공고번호는 검색 순서상 처음 것만 남긴다. 게시일을 모르는 후보는 BidResult를 만들 수 없어 뺀다."""
    by_no = {r.bid_no: r for r in results}
    rows, summaries, ids = [], {}, {}
    for c in candidates:
        meta = c["metadata"]
        no = meta.get("bid_no")
        if not no or no in ids:
            continue
        row = by_no.get(no)
        if row is None:
            posted = _date(meta.get("posted_at")) or _date(meta.get("known_at"))
            if posted is None:
                continue
            row = BidResult(bid_no=no, name=meta.get("title") or "", org=meta.get("agency") or "", posted_at=posted,
                            contract="미확인", outcome="미확인")
        rows.append(row)
        ids[no] = c["id"]
        if c.get("text"):
            summaries[no] = c["text"]
    return rows, summaries, ids


def reference_notes(refs: list[dict]) -> dict[str, str]:
    """R2 get_suitability_references 결과 → 공고번호별 한 줄. 값이 있는(검수 통과) 분야만 넣는다.
    미검수·날짜 미확인 참고는 fields가 비어 있어 빠진다. 과거 분류의 참고값이지 현재 판단이 아니다."""
    out = {}
    for r in refs:
        parts = [f"{f['name']}={f['value']}" + (f"({f['reason']})" if f.get("reason") else "")
                 for f in r.get("fields") or [] if f.get("value") is not None]
        if parts:
            out[r["bid_no"]] = ", ".join(parts)
    return out
