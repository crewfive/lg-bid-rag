"""유사 공고 매칭 Agent."""

from __future__ import annotations

from string import Template


from agent.agents.base import notice_values, won
from contracts.schemas import AnalyzeRequest, RfpSummary
from agent.sources.bid_results import BidResult


# ============================================================================
# 프롬프트 원문: Role → Goal → Backstory → Task (CrewAI Agent·Task와 같은 네 칸)
# 문구를 바꾸면 판정 결과가 달라질 수 있어, 고치면 측정을 다시 한다
# ============================================================================

# Role: 이 Agent는 누구인가
ROLE = "경쟁 환경 조사자"

# Goal: 끝내야 할 결과
GOAL = "과거 개찰결과에서 대상 공고와 실제로 비슷한 공고와 직전 사업을 골라 이유를 적는다"

# Backstory: 판단 기준과 하지 않는 일
BACKSTORY = """\
당신은 공공 SW 사업의 경쟁 환경 조사자입니다. 과거 개찰결과에서 대상 공고와 실제로 비슷한 사업과 같은 기관의 직전 사업을 골라, 왜 비슷한지 설명합니다. 숫자 집계는 하지 않습니다."""

# Task: 할 일과 출력. 출력 형식은 output.py의 MatchDraft
TASK_DESCRIPTION = Template("""\
# 대상 공고
- 공고명: $name
- 수요기관: $org
- 사업금액: $amount
- 사업 범위: $scope
- 분야: $domains

# 후보 공고 (대상 공고 게시일 이전 개찰결과)
$candidates

# 할 일
1. similar: 사업 성격(분야·범위·규모)이 실제로 비슷한 후보를 최대 5개 고르고, why_similar에 이유를 한 줄로 씁니다. 이름만 비슷하고 성격이 다르면 고르지 않습니다.
2. predecessor: 같은 수요기관의 같은 시스템 직전 사업(이전 연도 유지관리, 이전 단계 구축 등)이 후보에 있으면 고릅니다. 없으면 null.
3. 후보 목록에 있는 공고번호만 씁니다.""")


# ============================================================================
# Task의 $이름 칸을 채우는 함수 (프롬프트 문구 아님)
# ============================================================================


def task_description(
    *, request: AnalyzeRequest, requirements: RfpSummary, candidates: list[BidResult],
    summaries: dict[str, str] | None = None,
) -> str:
    return TASK_DESCRIPTION.safe_substitute(
        **notice_values(request), scope=requirements.scope.text,
        domains=", ".join(d.value for d in requirements.domains) or "없음",
        candidates=_candidates(candidates, summaries),
    )


def _candidates(rows: list[BidResult], summaries: dict[str, str] | None = None) -> str:
    """summaries: R2 후보의 과업 요약(공고번호별). 있을 때만 후보 아래 줄에 붙인다(없으면 원본과 같음)."""
    summaries = summaries or {}
    return "\n".join(
        f"- {r.bid_no} | {r.name} | {r.org} | {r.posted_at} | {won(r.amount)} | {r.contract} {r.outcome}"
        + (f"\n  과업 요약: {summaries[r.bid_no]}" if r.bid_no in summaries else "")
        for r in rows
    )
