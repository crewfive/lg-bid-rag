"""Agent 실행부.

- AgentRunner: Flow가 Agent 5개를 부르는 계약(프로토콜). 테스트는 가짜 Runner를 쓴다.
- CrewAgentRunner: 실제 구현 (CrewAI + OpenAI).
"""

from __future__ import annotations

import logging
import time
from typing import Literal, Protocol

from crewai import Crew
from pydantic import BaseModel, ValidationError

from agent.agents.eligibility import agent as eligibility
from agent.agents.eligibility.output import EligibilityDraft
from agent.agents.fitness import agent as fitness
from agent.agents.fitness.output import FitnessDraft
from agent.agents.matcher import agent as matcher
from agent.agents.matcher.output import MatchDraft
from agent.agents.requirements import agent as requirements
from agent.agents.requirements.output import RequirementsDraft
from agent.agents.verifier import agent as verifier
from agent.agents.verifier.output import RestrictionCheckDraft, VerificationDraft, VerifyItem, VerifyResult
from agent.tools.search_tool import r1_scope_for
from agent.flow.criteria_rules import RuleJudgement, mark_vat_unknown
from agent.knowledge.models import EligibilityCase, Knowledge, ProjectCase
from contracts.schemas import AnalyzeRequest, Competition, Eligibility, History, RfpSummary
from agent.sources.bid_results import BidResult, BidResultSource, FixtureBidResultSource
from agent.sources.documents import ParsedDocument

log = logging.getLogger(__name__)


class AgentRunner(Protocol):
    def judge_eligibility(
        self, *, request: AnalyzeRequest, docs: list[ParsedDocument], knowledge: Knowledge,
        cases: list[EligibilityCase], feedback: list[VerifyResult], human_notes: list[str],
    ) -> EligibilityDraft: ...

    def verify(
        self, *, items: list[VerifyItem], context: Literal["eligibility", "requirements"]
    ) -> VerificationDraft: ...

    def check_restrictions(self, *, groups: dict[str, list[tuple[str, str]]], clause: str = "") -> RestrictionCheckDraft: ...

    def analyze_requirements(
        self, *, request: AnalyzeRequest, docs: list[ParsedDocument], knowledge: Knowledge,
        feedback: list[VerifyResult], human_notes: list[str],
    ) -> RequirementsDraft: ...

    def match_similar(
        self, *, request: AnalyzeRequest, requirements: RfpSummary, candidates: list[BidResult],
        summaries: dict[str, str] | None = None,
    ) -> MatchDraft: ...

    def review_fitness(
        self, *, request: AnalyzeRequest, requirements: RfpSummary, eligibility: Eligibility,
        knowledge: Knowledge, cases: list[ProjectCase], history: History, competition: Competition,
        human_notes: list[str], decided: dict[str, RuleJudgement], similar: list[tuple[BidResult, str]],
        references: dict[str, str] | None = None,
    ) -> FitnessDraft: ...


def _kickoff(build, output: type[BaseModel], retries: int = 1):
    """Crew를 실행해 Draft 모델을 받는다. 출력이 모델로 검증되지 않으면 1회 재시도."""
    from agent.service import LLMOutputError

    last: Exception | None = None
    for attempt in range(retries + 1):
        crew: Crew = build()
        started = time.monotonic()
        result = crew.kickoff()
        usage = getattr(result, "token_usage", None)
        log.info("LLM 호출 %s (시도 %d): %.1f초%s", output.__name__, attempt + 1, time.monotonic() - started,
                 f", 토큰 {usage.total_tokens}" if getattr(usage, "total_tokens", None) else "")
        try:
            if isinstance(result.pydantic, output):
                return result.pydantic
            if result.json_dict:
                return output.model_validate(result.json_dict)
            return output.model_validate_json(result.raw)
        except (ValidationError, ValueError) as exc:
            last = exc
            log.warning("LLM 출력 검증 실패 (%s, 시도 %d): %s", output.__name__, attempt + 1, exc)
    raise LLMOutputError(f"{output.__name__} 출력 검증 실패: {last}")


class CrewAgentRunner:
    def __init__(self, bid_source: BidResultSource | None = None):
        self.bid_source = bid_source or FixtureBidResultSource()

    # kw는 Flow 단계 함수가 넘긴 그대로 build_crew에 넘긴다(qualification_pages·rfp_text는 노드가 채울 때만 있음).
    # 문서 검색 도구의 R1 범위는 request로 만든다(설정 R1_TOOL_SEARCH가 꺼져 있으면 None → 원본 검색).
    def judge_eligibility(self, **kw) -> EligibilityDraft:
        return _kickoff(lambda: eligibility.build_crew(**kw, r1_scope=r1_scope_for(kw["request"])), EligibilityDraft)

    def verify(self, *, items, context) -> VerificationDraft:
        return _kickoff(lambda: verifier.build_crew(items=items, context=context), VerificationDraft)

    def check_restrictions(self, *, groups, clause="") -> RestrictionCheckDraft:
        return _kickoff(lambda: verifier.build_restriction_crew(groups=groups, clause=clause), RestrictionCheckDraft)

    def analyze_requirements(self, **kw) -> RequirementsDraft:
        return _kickoff(lambda: requirements.build_crew(**kw, r1_scope=r1_scope_for(kw["request"])), RequirementsDraft)

    def match_similar(self, *, request, requirements, candidates, summaries=None) -> MatchDraft:
        return _kickoff(
            lambda: matcher.build_crew(request=request, requirements=requirements, candidates=candidates,
                                       bid_source=self.bid_source, summaries=summaries),
            MatchDraft,
        )

    def review_fitness(self, **kw) -> FitnessDraft:
        draft = _kickoff(lambda: fitness.build_crew(**kw), FitnessDraft)
        # 코드가 판정하지 못한 기준만 LLM 근거가 쓰인다. 그중 금액 기준에 '부가세 미확인'을 붙인다
        names = {c.criterion_id: c.name for c in kw["knowledge"].criteria if c.name not in kw["decided"]}
        return draft.model_copy(update={"criteria": [
            d.model_copy(update={"basis": mark_vat_unknown(names.get(d.criterion_id, ""), d.basis)})
            for d in draft.criteria
        ]})
