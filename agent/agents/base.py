"""Agent 5개가 공유하는 프롬프트 서식·LLM 생성."""

from __future__ import annotations

import os

from crewai import LLM

from agent.agents.verifier.output import VerifyResult
from agent.config import get_settings
from agent.knowledge.models import EligibilityCase
from contracts.schemas import AnalyzeRequest
from agent.sources.documents import ParsedDocument

MAX_DOC_CHARS = 40_000


def build_llm(role: str) -> LLM:
    """MODEL_<ROLE> 환경변수가 있으면 그 모델, 없으면 MODEL."""
    s = get_settings()
    model = os.getenv(f"MODEL_{role.upper()}", s.model)
    return LLM(model=model, temperature=0, timeout=s.llm_timeout)


# ---------------------------------------------------------------- 서식


def won(amount: int | None) -> str:
    if amount is None:
        return "알 수 없음"
    return f"{amount:,}원 (약 {amount / 100_000_000:.1f}억)"


def notice_values(req: AnalyzeRequest) -> dict[str, str]:
    n = req.notice
    return dict(
        name=n.name, bid_no=f"{n.bid_no}-{n.bid_ord}", org=n.org, amount=won(n.amount),
        notice_type={"NEW": "처음 공고", "CORRECTION": "정정공고", "REISSUE": "재공고"}[n.notice_type.value],
        notice_kind={"PPS": "조달청 공고", "SELF": "기관 자체공고"}[n.notice_kind.value],
        posted_at=n.posted_at.date().isoformat(),
    )


def screen_values_text(req: AnalyzeRequest) -> str:
    sv = req.screen_values
    return "\n".join(
        [
            f"- 대기업 참여 가능 표시(대기업SW사업자 참여제한 예외적용여부): {sv.large_company_allowed.value}",
            f"- 정보화사업: {sv.is_info_project.value}",
            f"- 중기간경쟁제품: {sv.sme_competition_product.value}",
            f"- 업종제한: {sv.industry_restriction.value}" + (f" ({sv.industry_restriction_text})" if sv.industry_restriction_text else ""),
            f"- 공동수급: {sv.joint_contract.value}",
            f"- 낙찰자 결정: {sv.evaluation_method or '-'} / 기술:가격 {sv.tech_price_ratio or '-'}",
        ]
    )


def attachments_text(docs: list[ParsedDocument]) -> str:
    if not docs:
        return "- (첨부 없음)"
    return "\n".join(
        f"- {d.file_id}: {d.file_name} [{d.kind.value}] "
        + (f"파싱 성공 {len(d.pages)}쪽" if d.ok else f"파싱 실패 ({d.fail_reason}) → 내용 확인 불가")
        for d in docs
    )


def pages_text(pages: list[dict]) -> str:
    if not pages:
        return "(해당 쪽을 찾지 못함)"
    return "\n\n".join(f"### {p['file_name']} (file_id={p['file_id']}, {p['kind']}) p.{p['page']}\n{p['text']}" for p in pages)


def documents_text(docs: list[ParsedDocument], limit: int = MAX_DOC_CHARS) -> str:
    out, used = [], 0
    for d in docs:
        if not d.ok:
            continue
        for p in d.pages:
            block = f"### {d.file_name} (file_id={d.file_id}, {d.kind.value}) {d.unit_label(p.page)}\n{p.text}"
            if used + len(block) > limit:
                out.append("... (이후 쪽 생략: document_search 도구 사용) ...")
                return "\n\n".join(out)
            out.append(block)
            used += len(block)
    return "\n\n".join(out) or "(파싱된 문서 없음)"


def pick_cases(cases: list[EligibilityCase], limit: int = 12) -> list[EligibilityCase]:
    """신호가 고르게 섞이도록 신호 묶음별로 돌아가며 고른다."""
    buckets: dict[str, list[EligibilityCase]] = {}
    for c in cases:
        buckets.setdefault(",".join(c.signal_codes), []).append(c)
    out: list[EligibilityCase] = []
    while len(out) < limit and any(buckets.values()):
        for k in list(buckets):
            if buckets[k] and len(out) < limit:
                out.append(buckets[k].pop(0))
    return out


def feedback_text(feedback: list[VerifyResult]) -> str:
    if not feedback:
        return ""
    lines = "\n".join(f"- {f.key}: {f.result} — {f.reason}" for f in feedback)
    return f"# 이전 답변의 근거 검증 결과 (아래 항목만 다시 확인해 고칠 것)\n{lines}"


def human_notes_text(notes: list[str]) -> str:
    if not notes:
        return ""
    return "# 담당자 확인 사항 (사실로 반영)\n" + "\n".join(f"- {n}" for n in notes)
