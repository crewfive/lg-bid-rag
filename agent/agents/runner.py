"""AgentRunner: 단계 함수가 Agent 5개를 부르는 계약(프로토콜). 구현은 chain_runner.ChainAgentRunner, 테스트는 가짜 Runner."""

from __future__ import annotations

from typing import Literal, Protocol

from agent.agents.eligibility.output import EligibilityDraft
from agent.agents.fitness.output import FitnessDraft, FitnessSummaryDraft
from agent.agents.matcher.output import MatchDraft
from agent.agents.requirements.output import RequirementsDraft
from agent.agents.verifier.output import RestrictionCheckDraft, VerificationDraft, VerifyItem, VerifyResult
from agent.flow.criteria_rules import RuleJudgement
from agent.knowledge.models import EligibilityCase, Knowledge, ProjectCase
from contracts.schemas import AnalyzeRequest, Competition, Eligibility, Fitness, History, RfpSummary
from agent.sources.bid_results import BidResult
from agent.sources.documents import ParsedDocument


class LLMOutputError(RuntimeError):
    """LLM 출력이 Draft 모델로 검증되지 않음 (재시도 후에도)."""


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

    def summarize_fitness(
        self, *, request: AnalyzeRequest, requirements: RfpSummary, eligibility: Eligibility, fitness: Fitness, grade: str,
    ) -> FitnessSummaryDraft: ...
