"""요구사항 분석 Agent."""

from __future__ import annotations

from string import Template

from crewai import Agent, Crew, Process, Task

from agent.agents.base import (
    build_llm,
    documents_text,
    feedback_text,
    human_notes_text,
    notice_values,
)
from agent.agents.requirements.output import RequirementsDraft
from agent.agents.verifier.output import VerifyResult
from contracts.schemas import AnalyzeRequest, AttachmentKind
from agent.sources.documents import ParsedDocument
from agent.tools.crew_tools import DocumentSearchTool


ROLE = "제안요청서(RFP) 분석가"
GOAL = "정밀 검토에 필요한 사업 요구사항과 평가 기준을 원문 근거와 함께 추출한다. 응찰 여부는 판단하지 않는다"
MAX_ITER = 8


def task_description(
    *, request: AnalyzeRequest, docs: list[ParsedDocument], feedback: list[VerifyResult], human_notes: list[str],
    rfp_text: str | None = None, **_
) -> str:
    """rfp_text: 그래프 노드가 미리 구한 문서 입력(R1 rfp_context). 없으면 원본 documents_text(제안요청서 먼저)."""
    if rfp_text is None:
        ordered = sorted(docs, key=lambda d: 0 if d.kind is AttachmentKind.RFP else 1)  # 제안요청서 먼저
        rfp_text = documents_text(ordered)
    return TASK_DESCRIPTION.safe_substitute(
        **notice_values(request), documents=rfp_text,
        human_notes=human_notes_text(human_notes), feedback=feedback_text(feedback),
    )


def build_crew(
    *, request: AnalyzeRequest, docs: list[ParsedDocument], feedback: list[VerifyResult], human_notes: list[str],
    rfp_text: str | None = None, r1_scope=None, **_
) -> Crew:
    agent = Agent(
        role=ROLE, goal=GOAL, backstory=BACKSTORY,
        tools=[DocumentSearchTool(docs, r1_scope=r1_scope)],
        llm=build_llm("requirements"), allow_delegation=False, max_iter=MAX_ITER, verbose=False,
    )
    task = Task(
        description=task_description(request=request, docs=docs, feedback=feedback, human_notes=human_notes,
                                     rfp_text=rfp_text),
        expected_output="RequirementsDraft 스키마를 따르는 JSON",
        agent=agent,
        output_pydantic=RequirementsDraft,
    )
    return Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)


# ---------------------------------------------------------------- 프롬프트 원문

BACKSTORY = """\
당신은 공공 SW 사업 제안요청서(RFP) 분석가입니다. 긴 제안요청서에서 정밀 검토에 필요한 사업 요구사항과 평가 기준을 원문 근거와 함께 뽑습니다. 응찰 여부는 판단하지 않습니다."""

TASK_DESCRIPTION = Template("""\
# 대상 공고
- 공고명: $name ($org)
- 공고 헤더 사업금액: $amount

# 문서 (쪽 번호 포함)
$documents
더 필요한 내용은 'document_search'(문서 검색) 도구로 찾으세요.

# 기준표_2026 분야 정의 (domains)
- JUDICIAL: 사법·수사 (법원·검찰·경찰·법무 업무 시스템. 결제대행 등 성격이 다른 서비스는 제외)
- AI_INTELLIGENT: AI·지능형 (AI, 지능형, 생성형, Agentic 등)
- ISP_ISMP: ISP·ISMP 계획수립 (정보화전략계획, 마스터플랜)
(SW가 아닌 용역인지는 코드가 세부품명으로 정하므로 판단하지 않습니다)

$human_notes
$feedback

# 할 일
1. scope(사업 범위), period(사업 기간), staffing(요구 인력), track_record(요구 실적), evaluation(평가 기준·배점), cautions(지체상금·하도급·보안 등 주의 조항)를 각각 한두 문장으로 요약합니다.
2. budget: 배정예산(부가세 포함)을 원 단위 정수로 냅니다.
3. 각 항목 evidence에 source(RFP 또는 NOTICE_DOC), file_id, page, quote를 넣습니다. quote는 원문 문장을 그대로 복사합니다(요약 금지, 길면 ' … '로 생략).
4. 문서에 없는 항목은 text='기재 없음', evidence=null.
5. domains: 해당하는 분야와 근거(basis)를 모두 넣습니다. 없으면 빈 배열.""")
