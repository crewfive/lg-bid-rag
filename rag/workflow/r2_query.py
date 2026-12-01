"""현재 공고와 RFP 요약에서 R2 과업 검색 질의를 만든다."""

from contracts.schemas import Notice, RfpSummary


def build_r2_query(notice: Notice, summary: RfpSummary) -> str:
    """확인된 공고명·분야·사업 범위만 사용한다. 기관은 검색 노드의 agency 인자로 따로 넘긴다.

    RfpSummary에는 구축 대상·주요 기능·산출물 전용 필드가 없다. 해당 내용이
    scope.text에 적혀 있으면 원문 그대로 포함하며, 비어 있으면 만들어 넣지 않는다.
    """
    def clean(value: str) -> str:
        text = " ".join(value.split())
        return "" if text == "기재 없음" else text

    parts = []
    seen = set()
    for value in (notice.name, *(domain.value for domain in summary.domains), summary.scope.text):
        text = clean(value)
        key = text.casefold()
        if text and key not in seen:
            parts.append(text)
            seen.add(key)
    return "\n".join(parts)
