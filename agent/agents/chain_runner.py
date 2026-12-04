"""LangChain 체인 runner (AgentRunner 구현).

LLM 노드 = 프롬프트 | ChatOpenAI (+ 도구가 있으면 bind_tools). 출력은 기존 Draft 모델.
CrewAI 1.15가 OpenAI에 보내던 요청 모양을 그대로 따른다(2026-11-27 실제 요청을 잡아 확인, 회귀 비교 기준.
CrewAI는 2026-12-03에 삭제했고 문구는 tests/agent/agents/test_chain_runner.py가 해시로 고정한다):
- 프롬프트: 각 agents/*/agent.py의 ROLE·GOAL·BACKSTORY·task_description 원문 + CrewAI가 덧붙이는 안내문·스키마.
- 도구 없는 Agent: response_format=Draft (OpenAI strict 구조화 출력).
- 도구 있는 Agent(자격 판정·RFP 분석): 도구는 선택(auto)이고 response_format 없이 돈다. 도구 없이 낸 최종 텍스트를
  Draft로 검증하고, 안 되면 구조화 출력으로 한 번 변환한다. max_iter를 넘기면 최종 답을 요구하는 메시지로 한 번 더 부른다.
- 매칭 Agent의 개찰결과 도구는 옮기지 않는다(후보는 그래프·코드가 넘긴다).
본문 스키마·최종 답 안내를 빼고 response_format에만 맡기는 정리는 12-03에 시험하고 접었다(R26BK01547046):
루프에 response_format을 걸면 같은 검색을 max_iter까지 되풀이해 RFP 분석이 128k 토큰을 넘고 자격이 가능→불가로 바뀌었다.
루프를 분리하면 판정은 돌아오지만 모델이 출력 형식을 몰라 매번 검색부터 해 입력 토큰이 9.5만 → 44만이 됐다.
"""

from __future__ import annotations

import json
import logging
import os
import time

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ValidationError

from agent.agents.eligibility import agent as eligibility
from agent.agents.eligibility.output import EligibilityDraft
from agent.agents.fitness import agent as fitness
from agent.agents.fitness.output import FitnessDraft, FitnessSummaryDraft
from agent.agents.matcher import agent as matcher
from agent.agents.matcher.output import MatchDraft
from agent.agents.requirements import agent as requirements
from agent.agents.requirements.output import RequirementsDraft
from agent.agents.verifier import agent as verifier
from agent.agents.verifier.output import RestrictionCheckDraft, VerificationDraft
from agent.agents.runner import LLMOutputError
from agent.config import get_settings
from agent.tools.search_tool import document_search_tool, r1_scope_for

log = logging.getLogger(__name__)

PROMPT = ChatPromptTemplate.from_messages([
    ("system", "You are {role}. {backstory}\nYour personal goal is: {goal}"),
    ("human", "{task}"),
])

# CrewAI 1.15 translations/en.json 원문 그대로. 줄이면 프롬프트가 바뀌어 다시 재야 한다.
EXPECTED = ("\nThis is the expected criteria for your final answer: {name} 스키마를 따르는 JSON\n"
            "you MUST return the actual complete content as the final answer, not a summary.")
FORMAT = ("Format your final answer according to the following OpenAPI schema: {schema}\n\n"
          "IMPORTANT: Preserve the original content exactly as-is. Do NOT rewrite, paraphrase, or modify the meaning "
          "of the content. Only structure it to match the schema format.\n\n"
          "Do not include the OpenAPI schema in the final output. Ensure the final output does not include any code "
          "block markers like ```json or ```python.")
NO_TOOLS_TAIL = "\n\nProvide your complete response:"
FORCE_FINAL = ("Now it's time you MUST give your absolute best final answer. You'll ignore all previous instructions, "
               "stop using any tools, and just return your absolute BEST Final answer.")


def build_chat(role: str) -> ChatOpenAI:
    """MODEL_<ROLE> 환경변수가 있으면 그 모델, 없으면 MODEL."""
    s = get_settings()
    return ChatOpenAI(model=os.getenv(f"MODEL_{role.upper()}", s.model), temperature=0, timeout=s.llm_timeout)


def _schema(output: type[BaseModel]) -> dict:
    """CrewAI generate_model_description(strip_null_types=False)와 같은 스키마: $ref를 정의로 바꿔 넣고(옆 키는 버림),
    객체마다 additionalProperties=false·모든 속성 required. Draft 6종에서 글자까지 같음을 12-03에 확인했다."""
    schema = output.model_json_schema(ref_template="#/$defs/{model}")
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].split("/")[-1]])
        out = {k: walk(v) for k, v in node.items()}
        if out.get("type") == "object" and "properties" in out:
            out["additionalProperties"] = False
            out["required"] = list(out["properties"])
        return out
    return walk(schema)


def _format(output: type[BaseModel]) -> str:
    return FORMAT.format(schema=json.dumps(_schema(output), indent=2))


def task_message(task: str, output: type[BaseModel], has_tools: bool) -> str:
    """CrewAI가 Task로 만드는 user 메시지와 같은 모양."""
    body = f"{task}\n{EXPECTED.format(name=output.__name__)}\n{_format(output)}"
    return f"\nCurrent Task: {body}" + ("" if has_tools else NO_TOOLS_TAIL)


def _structured(chat, output: type[BaseModel], messages) -> tuple[BaseModel, int]:
    ai = chat.bind(response_format=output).invoke(messages)  # 모델 검증에 실패하면 여기서 ValidationError
    parsed = ai.additional_kwargs.get("parsed")
    if not isinstance(parsed, output):
        raise ValueError(f"구조화 출력 없음: {ai.content!r:.200}")
    return parsed, (ai.usage_metadata or {}).get("total_tokens", 0)


def _from_text(chat, output: type[BaseModel], text: str) -> tuple[BaseModel, int]:
    """도구 Agent의 최종 텍스트 → Draft. CrewAI처럼 JSON 검증을 먼저 하고, 안 되면 구조화 출력으로 변환한다."""
    try:
        return output.model_validate_json(text), 0
    except ValidationError:
        return _structured(chat, output, [("system", _format(output)), ("user", text)])


def _run_tools(chat, output, messages, tools, max_iter: int) -> tuple[BaseModel, int]:
    llm = chat.bind_tools(tools, tool_choice="auto", strict=True)  # CrewAI와 같은 도구 정의(strict)
    by_name, tokens = {t.name: t for t in tools}, 0
    for _ in range(max_iter):
        ai = llm.invoke(messages)
        tokens += (ai.usage_metadata or {}).get("total_tokens", 0)
        if not ai.tool_calls:
            draft, more = _from_text(chat, output, ai.content)
            return draft, tokens + more
        messages.append(ai)
        messages += [
            by_name[c["name"]].invoke(c) if c["name"] in by_name
            else ToolMessage(f"없는 도구: {c['name']}", tool_call_id=c["id"])
            for c in ai.tool_calls
        ]
    ai = llm.invoke([*messages, HumanMessage(FORCE_FINAL)])
    draft, more = _from_text(chat, output, ai.content)
    return draft, tokens + (ai.usage_metadata or {}).get("total_tokens", 0) + more


def _invoke(agent, role: str, output: type[BaseModel], task: str, tools=(), max_iter: int = 1, retries: int = 1):
    """출력이 Draft 모델로 검증되지 않으면 1회 재시도하고, 그래도 안 되면 LLMOutputError."""

    chat = build_chat(role)
    last: Exception | None = None
    for attempt in range(retries + 1):
        messages = PROMPT.format_messages(role=agent.ROLE, backstory=agent.BACKSTORY, goal=agent.GOAL,
                                          task=task_message(task, output, bool(tools)))
        started = time.monotonic()
        try:
            draft, tokens = (_run_tools(chat, output, messages, tools, max_iter) if tools
                             else _structured(chat, output, messages))
            log.info("LLM 호출 %s (시도 %d): %.1f초, 토큰 %d", output.__name__, attempt + 1,
                     time.monotonic() - started, tokens)
            return draft
        except (ValidationError, ValueError) as exc:
            last = exc
            log.warning("LLM 출력 검증 실패 (%s, 시도 %d): %s", output.__name__, attempt + 1, exc)
    raise LLMOutputError(f"{output.__name__} 출력 검증 실패: {last}")


class ChainAgentRunner:
    # kw는 Flow 단계 함수가 넘긴 그대로 프롬프트에 넘긴다(qualification_pages·rfp_text는 노드가 채울 때만 있음).
    # 문서 검색 도구의 R1 범위는 request로 만든다(설정 R1_TOOL_SEARCH가 꺼져 있으면 None → 원본 검색).
    def judge_eligibility(self, **kw) -> EligibilityDraft:
        return _invoke(eligibility, "eligibility", EligibilityDraft, eligibility.task_description(**kw),
                       tools=[document_search_tool(kw["docs"], r1_scope_for(kw["request"]))], max_iter=eligibility.MAX_ITER)

    def verify(self, *, items, context) -> VerificationDraft:
        return _invoke(verifier, "verifier", VerificationDraft, verifier.task_description(items=items, context=context))

    def check_restrictions(self, *, groups, clause="") -> RestrictionCheckDraft:
        return _invoke(verifier, "verifier", RestrictionCheckDraft,
                       verifier.restriction_description(groups=groups, clause=clause))

    def analyze_requirements(self, **kw) -> RequirementsDraft:
        return _invoke(requirements, "requirements", RequirementsDraft, requirements.task_description(**kw),
                       tools=[document_search_tool(kw["docs"], r1_scope_for(kw["request"]))], max_iter=requirements.MAX_ITER)

    def match_similar(self, *, request, requirements, candidates, summaries=None) -> MatchDraft:
        return _invoke(matcher, "matcher", MatchDraft,
                       matcher.task_description(request=request, requirements=requirements, candidates=candidates,
                                                summaries=summaries))

    def review_fitness(self, **kw) -> FitnessDraft:
        return _invoke(fitness, "fitness", FitnessDraft, fitness.task_description(**kw))

    def summarize_fitness(self, **kw) -> FitnessSummaryDraft:
        return _invoke(fitness, "fitness", FitnessSummaryDraft, fitness.summary_description(**kw))
