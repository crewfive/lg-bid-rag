"""유사 공고 매칭 Agent."""

from __future__ import annotations

from string import Template

from crewai import Agent, Crew, Process, Task

from agent.agents.base import build_llm, notice_values, won
from agent.agents.matcher.output import MatchDraft
from contracts.schemas import AnalyzeRequest, RfpSummary
from agent.sources.bid_results import BidResult, BidResultSource
from agent.tools.crew_tools import BidResultSearchTool


def _candidates(rows: list[BidResult], summaries: dict[str, str] | None = None) -> str:
    """summaries: R2 후보의 과업 요약(공고번호별). 있을 때만 후보 아래 줄에 붙인다(없으면 원본과 같음)."""
    summaries = summaries or {}
    return "\n".join(
        f"- {r.bid_no} | {r.name} | {r.org} | {r.posted_at} | {won(r.amount)} | {r.contract} {r.outcome}"
        + (f"\n  과업 요약: {summaries[r.bid_no]}" if r.bid_no in summaries else "")
        for r in rows
    )


ROLE = "경쟁 환경 조사자"
GOAL = "과거 개찰결과에서 대상 공고와 실제로 비슷한 공고와 직전 사업을 골라 이유를 적는다"


def task_description(
    *, request: AnalyzeRequest, requirements: RfpSummary, candidates: list[BidResult],
    summaries: dict[str, str] | None = None,
) -> str:
    return TASK_DESCRIPTION.safe_substitute(
        **notice_values(request), scope=requirements.scope.text,
        domains=", ".join(d.value for d in requirements.domains) or "없음",
        candidates=_candidates(candidates, summaries),
    )


def build_crew(
    *, request: AnalyzeRequest, requirements: RfpSummary, candidates: list[BidResult], bid_source: BidResultSource,
    summaries: dict[str, str] | None = None,
) -> Crew:
    agent = Agent(
        role=ROLE, goal=GOAL, backstory=BACKSTORY,
        tools=[BidResultSearchTool(bid_source, before=request.notice.posted_at.date())],
        llm=build_llm("matcher"), allow_delegation=False, max_iter=5, verbose=False,
    )
    task = Task(
        description=task_description(request=request, requirements=requirements, candidates=candidates,
                                     summaries=summaries),
        expected_output="MatchDraft 스키마를 따르는 JSON",
        agent=agent,
        output_pydantic=MatchDraft,
    )
    return Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)


# ---------------------------------------------------------------- 프롬프트 원문

BACKSTORY = """\
당신은 공공 SW 사업의 경쟁 환경 조사자입니다. 과거 개찰결과에서 대상 공고와 실제로 비슷한 사업과 같은 기관의 직전 사업을 골라, 왜 비슷한지 설명합니다. 숫자 집계는 하지 않습니다."""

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
1. similar: 사업 성격이 실제로 비슷한 후보를 최대 3개 고르고, why_similar에 같은 점을 한 줄로 씁니다.
   - 주요 과업 유형(구축·고도화 / 유지관리·운영 / 장비·자원 공급 / 계획수립·컨설팅)과 분야가 둘 다 같을 때만 고릅니다. 하나라도 다르면 고르지 않습니다.
   - 이름만 비슷하거나, 같은 기술(AI·클라우드 등)을 쓰지만 하는 일이 다르면 고르지 않습니다. 비슷한 후보가 없으면 빈 목록입니다.
2. predecessor: 같은 수요기관의 같은 시스템 직전 사업(이전 연도 유지관리, 이전 단계 구축 등)이 후보에 있으면 고릅니다. 없으면 null.
3. 후보 목록에 있는 공고번호만 씁니다.""")
