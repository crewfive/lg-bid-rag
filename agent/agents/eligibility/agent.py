"""자격 판정 Agent."""

from __future__ import annotations

from string import Template

from crewai import Agent, Crew, Process, Task

from agent.agents.base import (
    attachments_text,
    build_llm,
    feedback_text,
    human_notes_text,
    notice_values,
    pages_text,
    pick_cases,
    screen_values_text,
)
from agent.agents.eligibility.output import EligibilityDraft
from agent.agents.verifier.output import VerifyResult
from agent.knowledge.company import company_profile
from agent.knowledge.models import EligibilityCase, Knowledge
from contracts.schemas import AnalyzeRequest, Mode
from agent.sources.documents import ParsedDocument
from agent.tools.crew_tools import DocumentSearchTool
from agent.tools.document_search import find_qualification_pages


def _signals(k: Knowledge) -> str:
    return "\n".join(f"- {s.code} [{s.group}] {s.signal} | 예시: {s.example} | 2026년 사례 {s.case_count}건" for s in k.signals)


_NA = "미기재"  # R3 새 후보 선례처럼 화면·사업 정보가 없는 사례
_REISSUE = {True: "재공고", False: "처음", None: "재공고 여부 미기재"}


def _r3_extra(c: EligibilityCase) -> str:
    """R3 선례에만 붙는 요약·적용 범위. 자격확인 시트 사례(case_id 없음)는 빈 문자열 → 원본 프롬프트와 같다."""
    if c.case_id is None:
        return ""
    scope = "미확인" if c.scope_limitations is None else ("제한 없음" if not c.scope_limitations else "; ".join(c.scope_limitations))
    summary = f" / 요약: {' / '.join(x.strip() for x in c.summary.splitlines() if x.strip())}" if c.summary else ""
    return f"{summary} / 적용 범위 제한: {scope}"


# R3 선례가 들어갈 때만 사례 목록 끝에 붙인다(자격확인 시트 사례만이면 원본 프롬프트와 같다).
# 정답셋 예비 측정에서 불가 선례 5건을 받은 가능 공고가 이 공고 근거 없이 불가로 기울어 확인 필요가 됐다(R26BK01453533)
R3_CASE_RULE = ("- 위 사례 중 과거 선례는 조건이 비슷한 과거 판단입니다. 선례의 판단을 이 공고에 옮기지 말고, "
                "이 공고 문서에 근거 문장이 있을 때만 그 문장으로 판정합니다.")


def _cases(cases: list[EligibilityCase]) -> str:
    picked = pick_cases(cases)
    rule = f"\n{R3_CASE_RULE}" if any(c.case_id for c in picked) else ""
    return "\n".join(
        f"- [{', '.join(c.signal_codes)}] {c.name} ({c.bid_no}, {_REISSUE[c.is_reissue]}, "
        f"화면 대기업 표시={c.screen_large_company or _NA}, 정보화사업={c.info_project or _NA}, 중기간={c.sme_product or _NA}) "
        f"→ 판단={c.verdict} / 근거 위치={c.evidence_location} / "
        f"근거 문장{'(원문 대조 전)' if c.evidence_verified is False else ''}: {c.evidence_text}{_r3_extra(c)}"
        for c in picked
    ) + rule or "- (참고 사례 없음)"


def _related(req: AnalyzeRequest) -> str:
    if req.mode is Mode.EVALUATION or not req.related_notices:
        return "- 없음"
    return "\n".join(
        f"- {r.bid_no}-{r.bid_ord} ({r.notice_type.value}, {r.posted_at.date()}): 이전 판정 {r.eligibility_overall or '없음'}"
        for r in req.related_notices
    )


def _industry_rules(req: AnalyzeRequest) -> dict[str, str]:
    if req.industry_check is not None:  # 서버가 면허제한정보 ↔ 등록업종을 코드로 대조함. LLM 판정은 쓰지 않는다
        return {"industry_rule": "코드가 판정하므로 판단하지 말고 verdict=NEEDS_CHECK, evidence source=SCREEN으로 둡니다",
                "industry_quote_rule": ""}
    return {"industry_rule": "업종 등록 제한 (회사 등록 업종과 대조)",
            "industry_quote_rule": "   - 화면 값이 SEE_NOTICE인 업종 제한은 공고서·제안요청서의 업종 요구 문장을 NOTICE_DOC 또는 RFP로 인용합니다 (file_id, page, quote 모두 필수).\n"}


ROLE = "공공 SW 입찰 참가자격 검토자"
GOAL = "공고의 입찰 참가자격을 문서 기준으로 회사 정보와 대조해 조건별로 판정하고 자격확인_2026 신호 코드를 붙인다"
MAX_ITER = 8


def task_description(
    *, request: AnalyzeRequest, docs: list[ParsedDocument], knowledge: Knowledge, cases: list[EligibilityCase],
    feedback: list[VerifyResult], human_notes: list[str], qualification_pages: list[dict] | None = None,
) -> str:
    """qualification_pages: 그래프 노드가 미리 구한 참가자격 근거(R1 qualification_evidence). 없으면 원본 find_qualification_pages."""
    pages = qualification_pages if qualification_pages is not None else find_qualification_pages(docs)
    return TASK_DESCRIPTION.safe_substitute(
        **notice_values(request),
        screen_values=screen_values_text(request),
        filter_flags="\n".join(f"- {f.code}: {f.message}" for f in request.filter_flags) or "- 없음",
        attachments=attachments_text(docs),
        related=_related(request),
        **_industry_rules(request),
        company=company_profile(request.notice.posted_at.date()).to_prompt(),
        signals=_signals(knowledge),
        cautions="\n".join(f"{i}. {c}" for i, c in enumerate(knowledge.eligibility_cautions, 1)),
        cases=_cases(cases),
        pages=pages_text(pages),
        human_notes=human_notes_text(human_notes),
        feedback=feedback_text(feedback),
    )


def build_crew(
    *, request: AnalyzeRequest, docs: list[ParsedDocument], knowledge: Knowledge, cases: list[EligibilityCase],
    feedback: list[VerifyResult], human_notes: list[str], qualification_pages: list[dict] | None = None,
    r1_scope=None,
) -> Crew:
    agent = Agent(
        role=ROLE, goal=GOAL, backstory=BACKSTORY,
        tools=[DocumentSearchTool(docs, r1_scope=r1_scope)],
        llm=build_llm("eligibility"), allow_delegation=False, max_iter=MAX_ITER, verbose=False,
    )
    task = Task(
        description=task_description(request=request, docs=docs, knowledge=knowledge, cases=cases,
                                     feedback=feedback, human_notes=human_notes,
                                     qualification_pages=qualification_pages),
        expected_output="EligibilityDraft 스키마를 따르는 JSON",
        agent=agent,
        output_pydantic=EligibilityDraft,
    )
    return Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=False)


# ---------------------------------------------------------------- 프롬프트 원문

BACKSTORY = """\
당신은 LG CNS 공공사업 담당자를 돕는 입찰 참가자격 검토자입니다. 나라장터 공고의 입찰 참가자격을 공고서·제안요청서 본문 기준으로 읽고, 회사 정보와 대조해 조건별로 판정합니다. 근거 문장 없이 결론을 내지 않으며, 모르면 '확인 필요'로 사람에게 넘깁니다. 응찰할 만한 사업인지(적합도)는 판단하지 않습니다."""

TASK_DESCRIPTION = Template("""\
# 대상 공고
- 공고명: $name
- 공고번호: $bid_no ($notice_type, $notice_kind)
- 수요기관: $org
- 사업금액: $amount
- 게시일: $posted_at

# 나라장터 상세 화면 값 (코드 그대로)
$screen_values
값 의미: YES=예, NO=아니오, SEE_NOTICE=공고서참조, EMPTY=값 없음(자체공고에서 기관이 칸을 안 채움), NO_FIELD=칸 자체가 없음.
EMPTY와 NO_FIELD는 '아니오'가 아닙니다.

# 규칙 필터가 단 표시
$filter_flags

# 첨부 파일과 파싱 결과
$attachments

# 같은 사업의 이전 공고 판정 (참고만. 자격은 이 공고 문서로 새로 판정)
$related

# 회사 정보
$company

# 자격 규칙 (자격확인_2026)
$signals

# 판단할 때 주의
$cautions

# 자격 사례 (기출 해설 · 근거 문장 인용 방식 참고용)
$cases

# 공고서·제안요청서의 입찰 참가자격 관련 쪽 (쪽 번호 포함)
$pages
필요하면 'document_search'(문서 검색) 도구로 다른 쪽을 더 찾아보세요.

$human_notes
$feedback

# 할 일
1. 아래 조건별로 하나씩 판정합니다. conditions에 반드시 4개 행을 넣고, 그 밖의 참가자격 조건(지역 제한, 인증 등)이 있으면 OTHER로 추가합니다. 수행 실적·투입 인력 요건은 제안요청서 분석이 맡으므로 넣지 않습니다.
   - LARGE_COMPANY: 대기업·상호출자제한기업집단 참여 제한 (소프트웨어 진흥법 48조)
   - INDUSTRY: $industry_rule
   - SME_COMPETITION: 공고 문서가 참여를 중소기업·소상공인으로 제한하는지 (중기간경쟁제품 지정 등)
   - JOINT_CONTRACT: 공동수급 허용 여부 (참여를 막지는 않음. 허용/불허 사실만 기록)
2. verdict: ELIGIBLE(참여 가능) / INELIGIBLE(참여 불가) / NEEDS_CHECK(확인 필요).
3. signal_codes: 해당하는 자격 규칙 코드(예: 가능-2, 불가-1). 없으면 빈 배열.
4. evidence:
   - 문서 근거면 source=NOTICE_DOC(공고서) 또는 RFP(제안요청서), file_id, page, quote.
   - quote는 원문 한 문장을 그대로 복사합니다. 요약·의역·단어 변경 금지. ' … '로 줄이지 않습니다. 길면 판단에 필요한 한 문장만 옮깁니다(가능-6·가능-7의 '첫 줄 … 끝 줄' 인용만 예외).
   - 화면 값만 근거면 source=SCREEN (quote 없음). 첨부 파일명이 근거면 source=FILE_NAME, quote=파일명.
5. 반드시 지킬 것:
   - 모든 행의 evidence를 채웁니다. ELIGIBLE(가능)도 예외가 아닙니다. 근거를 대지 못하면 NEEDS_CHECK로 냅니다.
   - 판정이 화면 값과 같을 때는 source=SCREEN으로 채웁니다 (예: 대기업 참여 화면 값 YES이고 가능).
$industry_quote_rule   - INELIGIBLE은 공고서·제안요청서 본문 인용이 있을 때만 냅니다. 화면 값이나 파일명만으로는 NEEDS_CHECK.
   - 불가-4(화면 아니오 + SW 사업 + 가능 문장 없음)는 참가자격 조항 전체를 읽었고 제안요청서까지 확인했을 때만 INELIGIBLE.
   - 과업 설명 문장(예: '대기업 참여 제한 예외 지원'은 수행사가 할 일)은 자격 근거가 아닙니다.
   - 가능 문장과 불가 문장이 함께 있으면 NEEDS_CHECK(보류-1).
   - 대기업·중소기업 제한 문장이 '없어서' 가능이면 가능-6(대기업) 또는 가능-7(중소기업)을 붙입니다. 이 신호는 입찰 참가자격 조항 전체와 제안요청서를 끝까지 읽었을 때만 씁니다(requirement_clause_fully_parsed=true, rfp_checked=true). evidence는 참가자격 조항의 첫 줄 … 끝 줄을 원문 그대로 인용합니다(source=NOTICE_DOC 또는 RFP, file_id, page). 끝까지 읽지 못했으면 보류-2로 NEEDS_CHECK.
   - 자체공고(SELF)는 정보화사업 칸과 관계없이 제안요청서로 SW 사업인지 확인합니다.
   - 회사 정보로 대조할 수 없는 조건은 NEEDS_CHECK.
   - 회사 정보는 공고 조건이 아닙니다. 인용(quote)은 공고서·제안요청서 원문에서만 가져옵니다.
6. is_sw_project: SW 사업(48조 적용 대상)인지와 sw_basis(근거 한 줄).
7. requirement_clause_fully_parsed: 입찰 참가자격 조항 전체를 읽었으면 true.
8. rfp_checked: 제안요청서의 참가자격·사업 내용까지 확인했으면 true.
9. reasoning은 한두 문장으로 씁니다.""")
