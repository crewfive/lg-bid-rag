"""적합도 기준 중 공고 정보(공고명·수요기관·사업금액)만으로 정해지는 기준은 코드가 판정한다.

같은 공고면 항상 같은 판정이 나오도록, 이 기준들은 LLM 판정을 쓰지 않는다.
- 사법·수사 분야: 공고명 키워드
- 사업금액 20억 이상: 추정가격 + 부가세 (부가세가 비면 추정가격으로 판정하고 '부가세 미확인' 표시, 추정가격도 없으면 제안요청서 분석 금액)
- AI·지능형 분야: 공고명 키워드 (점수 0, 참고 표시)
- ISP·ISMP 계획수립: 공고명 키워드 + 사업금액 10억 (금액은 위와 같은 방법)
- SW가 아닌 용역: 세부품명과 대분류 (ICT 서비스·정보통신방송서비스 → SW 사업, 그 밖의 대분류 → SW가 아닌 용역)
금액이 필요한데 공고·제안요청서 어디에도 없으면 판정하지 않고 LLM 판정을 쓴다 (근거에 '부가세 미확인' 표시, mark_vat_unknown).
'SW가 아닌 용역'은 공고명만으로 가를 수 없어(예: 기타사업지원서비스인 ISMP 수립) 세부품명으로 가른다.
기타사업지원서비스(SW·비SW가 섞임)이거나 세부품명·대분류를 모르면 자격 확인 Agent의 SW 사업 판단을 쓴다 (그것도 없으면 LLM 판정).
키워드는 기준표_2026 사업 사례 18건의 분야 표시와 모두 일치하도록 정했다 (tests/agent/flow/test_criteria_rules.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from contracts.schemas import CriterionResult, Notice, RfpSummary

EOK = 100_000_000

# 수요기관이 대법원이어도 전자지불대행처럼 사법 업무가 아닌 사업이 있어 기관명이 아니라 공고명으로 본다
JUDICIAL = re.compile(r"사법|수사|형사|영장|검찰|경찰|법원|재판")
AI = re.compile(r"(?<![A-Za-z])AI(?![A-Za-z])|인공지능|지능형|생성형|Agentic|LLM", re.IGNORECASE)
PLANNING = re.compile(r"(?<![A-Za-z])ISM?P(?![A-Za-z])|정보화\s*전략\s*계획|마스터\s*플랜", re.IGNORECASE)

AMOUNT_MIN = 20 * EOK
PLANNING_AMOUNT_MIN = 10 * EOK

# 세부품명 → SW 사업 여부. 기준표_2026 사업 사례·사례집 2026에 나온 품명만 넣었다.
# 기타사업지원서비스는 같은 품명에 SW 사업(KAC ISMP)과 비SW 사업(전자지불대행, 해양AI)이 섞여 있어 넣지 않는다.
SW_ITEMS = frozenset({
    "정보시스템개발서비스",
    "정보시스템유지관리서비스",
    "정보화전략계획서비스",
    "정보화프로젝트관리서비스",
    "정보인프라구축서비스",
})
NON_SW_ITEMS = frozenset({
    "기타연구조사서비스",
    "지식재산및특허연구조사서비스",
})
# 대분류로 정하기 (세부품명_목록.csv, 2026년 1월 용역 공고 184개 품명). 위 품명 목록에 없을 때 쓴다.
SW_CATEGORIES = frozenset({"ICT서비스", "정보통신방송서비스"})
SW_ITEM_EXCEPTIONS = frozenset({"정보통신감리용역", "정보통신설계용역", "정보화교육서비스"})
# 같은 품명에 IT 사업과 비IT 사업이 섞여 있어 품명만으로 정할 수 없는 것 → LLM 판정
MIXED_ITEMS = frozenset({"기타사업지원서비스"})


@dataclass(frozen=True)
class RuleJudgement:
    result: CriterionResult
    basis: str


def _met(ok: bool) -> CriterionResult:
    return CriterionResult.MET if ok else CriterionResult.NOT_MET


VAT_UNKNOWN = "부가세 미확인"
AMOUNT_CRITERIA = frozenset({"사업금액 20억 이상", "ISP·ISMP 계획수립"})


def _amount(notice: Notice, rfp: RfpSummary | None) -> tuple[int | None, str, str]:
    """(금액, 출처, 근거 끝에 붙일 표시). 화면(ui/app.py)이 "(코드 판정)" 글자로 코드 판정을 구분하므로 그대로 둔다.
    부가세 0원은 확인된 값으로 본다(빈 값 None과 다름)."""
    if notice.amount is not None:
        if notice.vat is not None:
            return notice.amount + notice.vat, "공고 사업금액(추정가격+부가세)", "(코드 판정)"
        # 이때 rfp.budget도 추정가격이라(assemble.api_budget) 제안요청서 금액으로 쓰지 않는다
        return notice.amount, "공고 추정가격", f"({VAT_UNKNOWN}) (코드 판정)"
    if rfp is not None and rfp.budget.amount is not None:
        return rfp.budget.amount, "제안요청서 사업금액", "(코드 판정)"
    return None, "", ""


def mark_vat_unknown(criterion: str, basis: str) -> str:
    """LLM이 금액 기준을 판정했을 때(코드가 쓸 금액이 없을 때) 근거에 '부가세 미확인'을 붙인다."""
    if criterion not in AMOUNT_CRITERIA or VAT_UNKNOWN in basis:
        return basis
    return f"{basis} ({VAT_UNKNOWN})".strip()


def _eok(v: int) -> str:
    return f"{v / EOK:.1f}억"


def _keyword(pattern: re.Pattern, name: str, label: str) -> RuleJudgement:
    m = pattern.search(name)
    if m:
        return RuleJudgement(CriterionResult.MET, f"공고명에 '{m.group(0)}' 포함 → {label} (코드 판정)")
    return RuleJudgement(CriterionResult.NOT_MET, f"공고명에 {label} 키워드 없음 (코드 판정)")


def sw_project(notice: Notice, is_sw_project: bool | None = None, sw_basis: str = "") -> tuple[bool | None, str]:
    """SW 사업인지 한 곳에서 정한다: 세부품명·대분류 → (모르면) 자격 확인 Agent 판단. (판정, 근거)"""
    sw = _is_sw_item(notice)
    if sw is not None:
        return sw, f"세부품명 '{notice.item_name}'" + (f" (대분류 {notice.item_category.strip()})" if notice.item_category else "")
    if is_sw_project is not None:
        return is_sw_project, f"자격 확인 Agent 판단 ({sw_basis or '근거 없음'})"
    return None, ""


def judge_by_rules(
    notice: Notice, rfp: RfpSummary | None, is_sw_project: bool | None = None, sw_basis: str = ""
) -> dict[str, RuleJudgement]:
    """기준 이름 → 코드 판정. 판정할 수 없는 기준은 넣지 않는다 (LLM 판정을 쓴다)."""
    out = {
        "사법·수사 분야": _keyword(JUDICIAL, notice.name, "사법·수사 분야"),
        "AI·지능형 분야": _keyword(AI, notice.name, "AI·지능형 분야"),
    }
    amount, src, tag = _amount(notice, rfp)
    if amount is not None:
        out["사업금액 20억 이상"] = RuleJudgement(
            _met(amount >= AMOUNT_MIN), f"{src} {_eok(amount)} {'≥' if amount >= AMOUNT_MIN else '<'} 20억 {tag}"
        )
    planning = PLANNING.search(notice.name)
    if planning is None:
        out["ISP·ISMP 계획수립"] = RuleJudgement(CriterionResult.MET, "공고명에 계획수립 키워드 없음 → 계획수립 사업 아님 (코드 판정)")
    elif amount is not None:
        ok = amount >= PLANNING_AMOUNT_MIN
        out["ISP·ISMP 계획수립"] = RuleJudgement(
            _met(ok), f"공고명에 '{planning.group(0)}' 포함, {src} {_eok(amount)} {'≥' if ok else '<'} 10억 {tag}"
        )
    sw, where = sw_project(notice, is_sw_project, sw_basis)
    if sw is not None:
        out["SW가 아닌 용역"] = RuleJudgement(
            CriterionResult.NOT_MET if sw else CriterionResult.MET,
            f"{where} → {'SW 사업' if sw else 'SW가 아닌 용역'} (코드 판정)",
        )
    return out


def _is_sw_item(notice: Notice) -> bool | None:
    """세부품명·대분류로 SW 사업인지. 정할 수 없으면 None (LLM 판정)."""
    item, category = _item_key(notice.item_name), _item_key(notice.item_category)
    if not item or item in MIXED_ITEMS:
        return None
    if item in SW_ITEMS or item in SW_ITEM_EXCEPTIONS:
        return True
    if item in NON_SW_ITEMS:
        return False
    if category:
        return category in SW_CATEGORIES
    return None


def _item_key(item_name: str | None) -> str:
    """'정보화프로젝트관리서비스(PMO)'처럼 괄호·공백이 붙어도 같은 품명으로 본다."""
    return re.sub(r"\(.*?\)|\s", "", item_name or "")
