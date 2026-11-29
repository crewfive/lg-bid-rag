"""근거 검증 Agent. 앞 Agent의 추론(reasoning)은 받지 않는다."""

from __future__ import annotations

from string import Template

from crewai import Agent, Crew, Process, Task

from agent.agents.base import build_llm
from agent.agents.verifier.output import RestrictionCheckDraft, VerificationDraft, VerifyItem

CONTEXT = {"eligibility": "입찰 참가자격 판정", "requirements": "제안요청서 요구사항 요약"}


def _items(items: list[VerifyItem]) -> str:
    return "\n\n".join(
        f"## key={i.key}\n- 주장: {i.claim}\n- 인용 (file_id={i.file_id}, p.{i.page}): {i.quote}\n- 해당 쪽 원문:\n{i.page_text}"
        for i in items
    )


ROLE = "독립 검증자"
GOAL = "인용이 주장을 의미상 실제로 뒷받침하는지 확인한다"


def _agent() -> Agent:
    return Agent(
        role=ROLE, goal=GOAL, backstory=BACKSTORY,
        tools=[],
        llm=build_llm("verifier"), allow_delegation=False, max_iter=3, verbose=False,
    )


def task_description(*, items: list[VerifyItem], context: str) -> str:
    return TASK_DESCRIPTION.safe_substitute(context=CONTEXT.get(context, context), items=_items(items))


def build_crew(*, items: list[VerifyItem], context: str) -> Crew:
    agent = _agent()
    task = Task(
        description=task_description(items=items, context=context),
        expected_output="VerificationDraft 스키마를 따르는 JSON",
        agent=agent,
        output_pydantic=VerificationDraft,
    )
    return Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)


ITEM_TITLE = {
    "LARGE_COMPANY": "대기업 참여 제한 (소프트웨어 진흥법 48조)",
    "SME_COMPETITION": "중소기업·소상공인 참여 제한",
}


def restriction_description(*, groups: dict[str, list[tuple[str, str]]], clause: str = "") -> str:
    """groups: 조건 → [(문장 번호, 문장)]. 코드가 첨부 문서 전체에서 뽑은 문장과 입찰참가자격 조항을 함께 보여 준다."""
    sentences = "\n\n".join(
        f"## item={item} ({ITEM_TITLE[item]})\n" + "\n".join(f"- [{sid}] {text}" for sid, text in rows)
        for item, rows in groups.items()
    )
    return RESTRICTION_TASK.safe_substitute(sentences=sentences, clause=clause or "(참가자격 조항을 찾지 못함)")


def build_restriction_crew(*, groups: dict[str, list[tuple[str, str]]], clause: str = "") -> Crew:
    agent = _agent()
    task = Task(
        description=restriction_description(groups=groups, clause=clause),
        expected_output="RestrictionCheckDraft 스키마를 따르는 JSON",
        agent=agent,
        output_pydantic=RestrictionCheckDraft,
    )
    return Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)


# ---------------------------------------------------------------- 프롬프트 원문

BACKSTORY = """\
당신은 독립 검증자입니다. 다른 사람이 쓴 주장과 인용을 원문과 대조해, 인용이 주장을 실제로 뒷받침하는지만 판단합니다. 주장을 만든 사람의 추론은 보지 않으며, 원문에 없는 내용을 추측으로 메우지 않습니다."""

TASK_DESCRIPTION = Template("""\
# 검증 대상 ($context)
$items

# 판정 기준
- PASS: 인용 문장이 해당 쪽 원문에 있고, 주장(판정·내용)을 의미상 직접 뒷받침함.
- MISMATCH: 인용이 주장과 다른 내용이거나 반대 결론을 뒷받침함. 과업 설명 문장(수행사가 할 일, 예: '대기업 참여 제한 예외 지원')을 입찰 참가자격 근거로 쓴 경우도 MISMATCH.
- INSUFFICIENT: 인용이 관련은 있으나 주장을 결론 내리기에 부족함.
- reason에는 판정 이유를 한 문장으로 씁니다. PASS면 비워도 됩니다.
- 모든 key에 대해 결과를 하나씩 냅니다.""")

RESTRICTION_TASK = Template("""\
# 대상 회사
LG CNS: 상호출자제한기업집단(LG) 소속 대기업. 중소기업·소상공인이 아니므로 중소기업(소상공인) 확인서를 낼 수 없음.

# 공고의 입찰참가자격 조항 (원문 앞부분)
$clause

# 확인할 문장 (공고서·제안요청서 전체에서 '대기업'·'상호출자'·'중소기업'·'소상공인'이 든 문장을 코드가 모두 뽑은 것)
$sentences

# 질문
item마다, LG CNS가 이 입찰에 '참가할 수 없게' 만드는 문장이 있는지 답합니다. 위 입찰참가자격 조항을 먼저 읽고 문장의 문맥을 판단합니다.
- 참가 불가로 봄: 입찰참가자격이 대기업·상호출자제한기업집단을 제외함 / 참가를 중소기업·소상공인으로 한정함 /
  중소기업(소상공인) 확인서를 '입찰 참가에 반드시 필요한 서류'로 요구함 (참가자격 조항이 중소기업 한정과 함께 요구하는 경우).
- 참가 불가가 아님: 확인서를 '해당자에 한함·해당 시' 제출 / 평가 가점·감점·우대 / 하도급·상생협력 / 대출·지원 제도 안내 /
  과업 설명 / 대기업 참여를 허용하는 예외 문장(48조 3항 예외 등) / 참가자격 조항에 중소기업 한정이 없는데 구비서류 목록에 확인서만 있는 경우.
- 참가 제한은 입찰참가자격 조항에 적혀 있어야 합니다. 구비서류·제출서류 목록에 예시로 나온 확인서는 LG CNS가 자기 참가자격을 증명하는
  서류만 내면 되므로 제한이 아닙니다. 순서: (1) 입찰참가자격 조항에 중소기업·소상공인 한정이 있는지 → (2) 있으면 그 문장 번호를 고릅니다.
- 참가 불가 문장이 있으면 restricted=true와 그 문장 번호(sentence_id)를 씁니다. 번호 없이 restricted=true는 쓰지 않습니다.
- 참가자격 조항과 문장을 모두 보고도 판단할 수 없을 때만 restricted=true로 답합니다 (사람이 확인).
- reason에는 판단 이유를 한 문장으로 씁니다. 확인서 문장이면 '필수 서류인지, 해당자 제출인지'를 밝힙니다.
- 위에 나온 item마다 결과를 하나씩 냅니다.""")
