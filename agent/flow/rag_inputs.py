"""그래프가 넘긴 R2·R3 검색 결과({id, text, score, metadata})를 Agent 입력으로 바꾼다.

검색 결과는 원본 그대로 받는다(변환은 Agent 쪽 몫, R2_R3_연동_재현_안내 4절).
R3 선례는 참고 자료이고 현재 공고 원문 근거를 대체하지 않는다.
"""

from __future__ import annotations

from agent.knowledge.models import EligibilityCase


def precedent_cases(hits: list[dict]) -> tuple[list[EligibilityCase], list[dict]]:
    """R3 retrieve_for_agent 결과 → 자격 사례. case_ready가 아니면(미검수·날짜 미확인·필드 누락) 빼고
    (id, reference_status, case_missing_fields)를 돌려준다. 결과가 있었는데 전부 빠지면 '0건'이 아니라 '입력 자료 미준비'다."""
    cases, skipped = [], []
    for hit in hits:
        meta = hit["metadata"]
        if meta.get("case_ready"):
            cases.append(EligibilityCase(**{k: meta[k] for k in EligibilityCase.model_fields}))
        else:
            skipped.append({"id": hit["id"], "reference_status": meta.get("reference_status"),
                            "case_missing_fields": meta.get("case_missing_fields")})
    return cases, skipped
