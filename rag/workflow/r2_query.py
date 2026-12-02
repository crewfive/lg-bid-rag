"""RFP 사업 범위의 과업 서술에서 R2 검색 질의를 만든다."""

from contracts.schemas import Notice, RfpSummary


def build_r2_query(notice: Notice, summary: RfpSummary) -> str:
    """scope.text만 사용한다. 기관은 검색 노드의 agency 인자로 따로 넘긴다."""
    text = " ".join(summary.scope.text.split())
    return "" if text == "기재 없음" else text
