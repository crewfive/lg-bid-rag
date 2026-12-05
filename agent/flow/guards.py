"""코드 가드 (설계 6장 G1~G10). LLM 출력이 규칙을 어겨도 최종 결과는 여기서 결정된다."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from agent.agents.eligibility.output import DraftCondition, EligibilityDraft
from agent.agents.evidence import DraftEvidence
from agent.agents.verifier.output import RestrictionResult, VerifyResult
from contracts.schemas import (
    AnalyzeRequest,
    AttachmentKind,
    Condition,
    ConditionItem,
    Eligibility,
    Evidence,
    EvidenceSource,
    Match,
    NoticeKind,
    Overall,
    ScreenValue,
    Verdict,
)
from agent.sources.documents import ParsedDocument
from agent.tools.quote_check import check_quote, normalize

log = logging.getLogger(__name__)
DOC_SOURCES = {EvidenceSource.NOTICE_DOC, EvidenceSource.RFP}
FIXED_ITEMS = [
    ConditionItem.LARGE_COMPANY,
    ConditionItem.INDUSTRY,
    ConditionItem.SME_COMPETITION,
    ConditionItem.JOINT_CONTRACT,
]
ITEM_LABELS = {
    ConditionItem.LARGE_COMPANY: "대기업 참여제한",
    ConditionItem.INDUSTRY: "업종제한",
    ConditionItem.SME_COMPETITION: "중기간경쟁제품",
    ConditionItem.JOINT_CONTRACT: "공동수급",
}
SCREEN_TEXT = {
    ScreenValue.YES: "예",
    ScreenValue.NO: "아니오",
    ScreenValue.SEE_NOTICE: "공고서참조",
    ScreenValue.EMPTY: "값 없음",
    ScreenValue.NO_FIELD: "칸 없음",
    ScreenValue.ALLOWED: "허용",
    ScreenValue.NOT_ALLOWED: "불허",
}
SME_FILE_KEYWORDS = ("중기간", "중소기업자간")
# 중기간경쟁제품(중소기업·소상공인만 참여) 제한 문장으로 인정하는 표현. normalize() 후 비교
SME_RESTRICTION_KEYWORDS = tuple(
    normalize(k) for k in (
        "중기간", "중소기업자간", "중소기업확인서", "중소기업ㆍ소상공인", "소상공인확인서",
        "중소기업만", "중소기업자만", "소상공인만",
    )
)
# 신호 코드가 가리키는 조건 (자격확인_2026 '자격 규칙'). 없는 코드(보류-1·3)는 어느 조건에나 붙을 수 있음
SIGNAL_ITEMS = {
    **{f"가능-{i}": ConditionItem.LARGE_COMPANY for i in range(1, 7)},
    "가능-7": ConditionItem.SME_COMPETITION,
    "불가-1": ConditionItem.LARGE_COMPANY,
    "불가-2": ConditionItem.LARGE_COMPANY,
    "불가-3": ConditionItem.SME_COMPETITION,
    "불가-4": ConditionItem.LARGE_COMPANY,
    "불가-5": ConditionItem.INDUSTRY,
    "보류-2": ConditionItem.LARGE_COMPANY,
}
# '제한 문구가 없음' 신호 (자격확인_2026 가능-6·7). 없는 문장은 인용할 수 없으므로 코드가 문서 전체를 확인한다.
NO_RESTRICTION_SIGNALS = {
    "가능-6": ConditionItem.LARGE_COMPANY,
    "가능-7": ConditionItem.SME_COMPETITION,
}
# 코드가 첨부 문서 전체에서 뽑는 '관련 문장'의 단어. 이 단어가 든 문장이 하나도 없으면 바로 가능,
# 있으면 그 문장들만 근거 검증 Agent에게 보여 주고 참여 제한 문장인지 묻는다.
RESTRICTION_WORDS = {
    ConditionItem.LARGE_COMPANY: ("대기업", "상호출자"),
    ConditionItem.SME_COMPETITION: ("중소기업", "소상공인", "소기업", "중기간경쟁"),  # '중기간'만 쓰면 '집중 기간'에 걸림
}
# 관련 문장 중 참가를 막는다는 표현이 분명한 문장. 중기간은 불가-3, 대기업은 사람 확인 (Agent에게 묻지 않음). normalize() 후 비교
HARD_RESTRICTION_MARKERS = {
    ConditionItem.LARGE_COMPANY: tuple(normalize(k) for k in ("참여할 수 없", "참여 불가", "참가할 수 없")),
    # '확인서'는 넣지 않는다: 참가 필수 서류인지 '해당자 제출'(가점 등)인지는 문맥을 읽어야 해서 근거 검증 Agent가 판단한다
    ConditionItem.SME_COMPETITION: tuple(normalize(k) for k in (
        "만 참여", "참여할 수 없", "제한경쟁", "중소기업자간", "중기간경쟁",
    )),
}
# 중소기업 한정 근접 규칙 (normalize() 후 글자 수). '로 한정' 단순 포함은 '관리확인서(사업분야가 … 으로 한정)'에 걸려서 바꿨다.
# '중소기업|소상공인' 뒤 10글자 안에 끝말이 오면 걸림. '로 제한' 바로 뒤 부정형이거나 일치 구간에 '중견'이 있으면 제외
SME_NEAR_START = re.compile(r"중소기업|소상공인")
SME_NEAR_RULE = re.compile(r"(?:중소기업|소상공인).{0,10}?(?:로한정|에한하여|에한함|만입찰|만참여|만참가|로제한(?!하지않|되지않|없음))")


def _sme_near_restriction(text: str) -> bool:
    k = normalize(text)
    for s in SME_NEAR_START.finditer(k):
        m = SME_NEAR_RULE.match(k, s.start())
        if m and "중견" not in m.group(0):
            return True
    return False
# 참여 제한 문장이라면 들어 있어야 하는 표현. Agent가 고른 '제한 문장'에 이 표현이 하나도 없으면 제한 근거로 인정하지 않는다
PARTICIPATION_WORDS = tuple(normalize(k) for k in ("참여", "참가", "자격", "제한", "한정", "확인서", "소지", "입찰"))
MAX_CANDIDATES = 20  # 조건마다 Agent에게 보여 줄 문장 수 상한
SCREEN_EVIDENCE = Evidence(source=EvidenceSource.SCREEN, label="상세 화면", verified=True)
INDUSTRY_EVIDENCE = Evidence(source=EvidenceSource.SCREEN, label="면허제한정보 · 등록업종 대조", verified=True)
JOINT_NOTE = "공동수급 여부는 참여 자격을 막지 않음 (LG CNS 단독 입찰 가능)"
VERDICT_TEXT = {Verdict.ELIGIBLE: "가능", Verdict.INELIGIBLE: "불가"}
# 근거 요약(waiting_reason)에 쓰는 문장. 상세 사유는 각 행의 doc_text에 남긴다
MISMATCH_REASON = "화면값과 공고서 본문이 달라 확인이 필요합니다"
INSUFFICIENT_REASON = "근거가 부족하므로 확인이 필요합니다"
UNREADABLE_REASON = "문서를 읽지 못해 확인이 필요합니다"


def condition_key(c: DraftCondition) -> str:
    return f"{c.item.value}:{c.item_label or ''}"


# ---------------------------------------------------------------- evidence


def evidence_label(source: EvidenceSource, page: int | None, doc: ParsedDocument | None = None) -> str:
    """doc이 쪽 경계를 모르는 HWP(unit=chunk)면 'p.N' 대신 '구간 N'으로 표시한다."""
    where = (doc.unit_label(page) if doc else f"p.{page}") if page else None
    if source is EvidenceSource.NOTICE_DOC:
        return f"공고서 {where}" if where else "공고서"
    if source is EvidenceSource.RFP:
        return f"제안요청서 {where}" if where else "제안요청서"
    return {
        EvidenceSource.SCREEN: "상세 화면",
        EvidenceSource.FILE_NAME: "첨부 파일명",
        EvidenceSource.HUMAN: "담당자 판정",
        EvidenceSource.BID_RESULT: "개찰결과",
        EvidenceSource.HEADER: "공고 헤더",
    }[source]


def to_evidence(d: DraftEvidence | None, docs: list[ParsedDocument]) -> Evidence | None:
    """label·verified를 채운다. 문서 근거는 인용 대조(G10: 없는 파일·쪽이면 verified=False)."""
    if d is None or d.source is None:
        return None
    if d.source in DOC_SOURCES:
        verified = check_quote(docs, d.file_id, d.page, d.quote)
    elif d.source is EvidenceSource.FILE_NAME:
        verified = bool(d.quote) and any(d.quote in doc.file_name for doc in docs)
    elif d.source is EvidenceSource.HUMAN:
        verified = False  # 담당자 근거는 resume에서 코드만 만든다. LLM이 낸 HUMAN은 믿지 않음
    else:
        verified = True  # SCREEN / HEADER / BID_RESULT 는 입력값 자체가 근거
    return Evidence(
        source=d.source, file_id=d.file_id, page=d.page, quote=d.quote,
        label=evidence_label(d.source, d.page, next((x for x in docs if x.file_id == d.file_id), None)),
        verified=verified,
    )


# ---------------------------------------------------------------- 화면값 · match


def screen_value(request: AnalyzeRequest, item: ConditionItem) -> ScreenValue | None:
    sv = request.screen_values
    return {
        ConditionItem.LARGE_COMPANY: sv.large_company_allowed,
        ConditionItem.INDUSTRY: sv.industry_restriction,
        ConditionItem.SME_COMPETITION: sv.sme_competition_product,
        ConditionItem.JOINT_CONTRACT: sv.joint_contract,
    }.get(item)


def screen_text(request: AnalyzeRequest, value: ScreenValue | None) -> str | None:
    if value is None:
        return None
    if value is ScreenValue.SEE_NOTICE and request.screen_values.industry_restriction_text:
        return request.screen_values.industry_restriction_text
    return SCREEN_TEXT[value]


def _screen_implied(item: ConditionItem, value: ScreenValue | None) -> Verdict | None:
    """화면값만 봤을 때의 판정. 판단할 수 없으면 None."""
    if item is ConditionItem.LARGE_COMPANY:
        return {ScreenValue.YES: Verdict.ELIGIBLE, ScreenValue.NO: Verdict.INELIGIBLE}.get(value)
    if item is ConditionItem.SME_COMPETITION:
        return {ScreenValue.YES: Verdict.INELIGIBLE, ScreenValue.NO: Verdict.ELIGIBLE}.get(value)
    if item is ConditionItem.JOINT_CONTRACT and value in (ScreenValue.ALLOWED, ScreenValue.NOT_ALLOWED):
        return Verdict.ELIGIBLE  # 공동수급 여부는 참여 자격을 막지 않음
    return None


def _doc_failed(ev: Evidence | None, docs: list[ParsedDocument]) -> bool:
    if ev is None or ev.source not in DOC_SOURCES:
        return False
    doc = next((d for d in docs if d.file_id == ev.file_id), None)
    return doc is not None and not doc.ok


def compute_match(
    item: ConditionItem, value: ScreenValue | None, verdict: Verdict, ev: Evidence | None,
    docs: list[ParsedDocument],
) -> Match | None:
    if _doc_failed(ev, docs):
        return Match.UNVERIFIABLE
    if verdict is Verdict.NEEDS_CHECK:
        return Match.MISMATCH
    has_doc = ev is not None and ev.source in DOC_SOURCES and ev.verified
    implied = _screen_implied(item, value)
    if implied is None:
        return Match.DOC_PRIORITY if has_doc else (Match.MATCH if value is not None else None)
    if implied is verdict:
        return Match.MATCH
    return Match.DOC_PRIORITY if has_doc else Match.MISMATCH


def display_doc_text(c: DraftCondition, ev: Evidence | None, verdict: Verdict, note: str | None) -> str | None:
    """화면 '공고서 본문' 칸에 보여 줄 문장. LLM이 비워 둬도 코드가 근거 인용·확인 필요 사유로 채운다."""
    ai_text = c.doc_text or c.reasoning or None
    if verdict is Verdict.NEEDS_CHECK:
        if note and ai_text and ai_text != note:
            return f"{note} (AI 판단: {ai_text})"
        return note or ai_text or "본문에서 확인된 근거가 없음"
    quote = ev.quote if ev and ev.verified and ev.source in DOC_SOURCES | {EvidenceSource.FILE_NAME} else None
    return c.doc_text or quote


# ---------------------------------------------------------------- 가드


def _sme_doc_backed(ev: Evidence | None) -> bool:
    """원문에서 확인된 인용이 실제로 중소기업 참여 제한 문장인지."""
    if ev is None or ev.source not in DOC_SOURCES or not ev.verified or not ev.quote:
        return False
    quote = normalize(ev.quote)
    return any(k in quote for k in SME_RESTRICTION_KEYWORDS)


def _decision_rule(
    c: DraftCondition, ev: Evidence | None, request: AnalyzeRequest
) -> tuple[Verdict, Evidence | None, str | None] | None:
    """LLM 판단에 맡기지 않는 결정 규칙. 해당하면 (판정, 근거, 사유), 아니면 None.

    - 공동수급: 참여 자격을 막지 않으므로 항상 가능 (자격확인_2026 주의 9)
    - 중기간경쟁제품: 원문의 중소기업 참여 제한 문장이 확인될 때만 불가.
      그런 문장이 없으면 화면 '아니오'는 가능, 화면값이 없으면 불가 판정은 확인 필요
    """
    verdict = Verdict(c.verdict)
    if c.item is ConditionItem.JOINT_CONTRACT:
        return Verdict.ELIGIBLE, ev, None if verdict is Verdict.ELIGIBLE else JOINT_NOTE
    if c.item is not ConditionItem.SME_COMPETITION or _sme_doc_backed(ev):
        return None
    if screen_value(request, c.item) is ScreenValue.NO:
        note = None if verdict is Verdict.ELIGIBLE else "문서에 중소기업 참여 제한 문장이 없어 화면값(아니오)으로 판정"
        return Verdict.ELIGIBLE, SCREEN_EVIDENCE, note
    if verdict is Verdict.INELIGIBLE:
        return Verdict.NEEDS_CHECK, ev, "불가 판정의 근거가 중소기업 참여 제한 문장이 아님"
    return None


def is_absence_claim(c: DraftCondition, draft: EligibilityDraft | None = None) -> bool:
    """Agent가 '가능, 제한 문구 없음'(가능-6·7)으로 낸 행. 인용할 문장이 없으므로 근거 검증·재작업 대상에서 빼고,
    가드가 문서 전체로 다시 확인한다 (absence_outcome)."""
    return Verdict(c.verdict) is Verdict.ELIGIBLE and any(NO_RESTRICTION_SIGNALS.get(s) is c.item for s in c.signal_codes)


@dataclass(frozen=True)
class Candidate:
    sid: str  # 문장 번호 (L1, S1 …)
    file_id: str
    page: int
    text: str
    kind: AttachmentKind


_SENTENCE_SPLIT = re.compile(r"(?<=[.。])\s+|\s+(?=[○◦□■▪•※◇◆▶-]\s)|\s+(?=\d{1,2}[.)]\s)|\s+(?=[가-하][.)]\s)|\s+(?=\(\d{1,2}\)\s)")


def restriction_candidates(item: ConditionItem, docs: list[ParsedDocument]) -> list[Candidate]:
    """첨부 문서 전체에서 item 관련 단어가 든 문장을 뽑는다 (공고서·제안요청서·기타 모두, 같은 문장은 한 번만)."""
    words = [normalize(w) for w in RESTRICTION_WORDS.get(item, ())]
    prefix = "L" if item is ConditionItem.LARGE_COMPANY else "S"
    out, seen = [], set()
    for d in docs:
        if not d.ok:
            continue
        for p in d.pages:
            for sent in _SENTENCE_SPLIT.split(" ".join(p.text.split())):
                key = normalize(sent)
                if not key or key in seen or not any(w in key for w in words):
                    continue
                seen.add(key)
                out.append(Candidate(f"{prefix}{len(out) + 1}", d.file_id, p.page, sent[:300], d.kind))
                if len(out) >= MAX_CANDIDATES:
                    return out
    return out


def restriction_quote_fallback(item: ConditionItem, docs: list[ParsedDocument]) -> Candidate | None:
    """Agent가 불가로 판단했는데 인용을 원문과 다르게 옮긴 경우, 문서 전체에서 확실한 제한 표현이 든 문장을 찾는다.
    (복지행정 실제 실행: '… 대기업 및 중견기업인 소프트웨어사업자는 본 입찰에 참여할' 인용이 원문 대조 실패)"""
    return next((x for x in restriction_candidates(item, docs) if has_hard_restriction(item, [x])), None)


_CLAUSE_HEAD = re.compile(r"입\s*찰\s*참\s*가\s*자\s*격|참\s*가\s*자\s*격")
_CLAUSE_END = re.compile(r"구\s*비\s*서\s*류|제\s*출\s*서\s*류")
CLAUSE_LIMIT = 2500


def qualification_cores(docs: list[ParsedDocument]) -> list[tuple[str, str]]:
    """공고서·제안요청서마다 '입찰참가자격' 조항 본문 [(file_id, 본문)]. '구비서류'·'제출서류'가 나오면 거기까지만
    (춘해: 참가자격 가~바 다음의 '4 입찰참가 등록 구비서류' 목록은 조항이 아님)."""
    out = []
    for kind in (AttachmentKind.NOTICE_DOC, AttachmentKind.RFP):
        for d in docs:
            if not (d.ok and d.kind is kind):
                continue
            text = "\n".join(p.text for p in d.pages)
            m = _CLAUSE_HEAD.search(text)
            if not m:
                continue
            body = text[m.start():m.start() + CLAUSE_LIMIT]
            end = _CLAUSE_END.search(body, 10)
            out.append((d.file_id, " ".join((body[:end.start()] if end else body).split())))
    return out


def qualification_clause(docs: list[ParsedDocument]) -> str:
    """근거 검증 Agent에게 보여 줄 입찰참가자격 조항 (문서별로 이어 붙임)."""
    return "\n".join(f"[{fid}] {text}" for fid, text in qualification_cores(docs))


def _clause_mentions(item: ConditionItem, docs: list[ParsedDocument]) -> bool | None:
    """참가자격 조항에 item 관련 단어가 있는지. 조항을 하나도 찾지 못하면 None (판단 불가)."""
    cores = qualification_cores(docs)
    if not cores:
        return None
    words = [normalize(w) for w in RESTRICTION_WORDS[item]]
    return any(w in normalize(text) for _, text in cores for w in words)


def sme_clause_clear(item: ConditionItem, docs: list[ParsedDocument]) -> bool:
    return item is ConditionItem.SME_COMPETITION and _clause_mentions(item, docs) is False


# 평가 방법 안내 문장. 제한 조건을 언급만 하고 참가를 막지 않는다
# (R26BK01547046 공고서 p.3 "※ 중소기업으로 입찰참가 제한하거나 중소기업자간 경쟁제품의 경우 신인도 평가를 적용하지 않으며"가
#  '중소기업자간'에 걸려 틀린 불가-3으로 조기 종료됐다. 정답셋 49건에서 이 규칙으로 바뀌는 공고는 이 1건)
NOT_RESTRICTION_CONTEXT = tuple(normalize(k) for k in ("신인도",))


def has_hard_restriction(item: ConditionItem, cands: list[Candidate]) -> bool:
    cands = [x for x in cands if not any(w in normalize(x.text) for w in NOT_RESTRICTION_CONTEXT)]
    if any(m in normalize(x.text) for x in cands for m in HARD_RESTRICTION_MARKERS.get(item, ())):
        return True
    return item is ConditionItem.SME_COMPETITION and any(_sme_near_restriction(x.text) for x in cands)


def absence_applicable(c: DraftCondition, value: ScreenValue | None, docs: list[ParsedDocument]) -> bool:
    """화면 칸이 없는(자체공고) 대기업·중기간 행이고 공고서를 읽은 경우. 제안요청서는 있으면 같이 본다
    (2026-10-17: 제안요청서가 없는 공고는 공고서가 판단할 수 있는 유일한 문서이므로 공고서만으로 판단)."""
    if c.item not in RESTRICTION_WORDS or value not in (ScreenValue.NO_FIELD, ScreenValue.EMPTY, None):
        return False
    if any(s in ("보류-1", "보류-3") for s in c.signal_codes):
        return False
    return any(d.ok and d.kind is AttachmentKind.NOTICE_DOC for d in docs)


def needs_restriction_review(c: DraftCondition, value: ScreenValue | None, docs: list[ParsedDocument]) -> bool:
    """근거 검증 Agent에게 관련 문장 판단을 맡길 행 (Agent가 확인 필요로 남겼거나, 문서 근거 없이 '가능'이라 한 행)."""
    if not absence_applicable(c, value, docs) or Verdict(c.verdict) is Verdict.INELIGIBLE:
        return False
    ev = c.evidence
    no_doc = ev is None or ev.source not in DOC_SOURCES
    return Verdict(c.verdict) is Verdict.NEEDS_CHECK or is_absence_claim(c) or no_doc


ABSENCE_TEXT = {ConditionItem.LARGE_COMPANY: "대기업 참여 제한", ConditionItem.SME_COMPETITION: "중소기업 참여 제한"}
ABSENCE_SIGNAL = {item: code for code, item in NO_RESTRICTION_SIGNALS.items()}


def absence_outcome(
    item: ConditionItem, docs: list[ParsedDocument], review: RestrictionResult | None
) -> tuple[Verdict, str, Evidence | None, str | None]:
    """(판정, 화면에 보일 설명, 근거, 신호 코드). 국가기관등은 대기업 참여제한 적용 여부를 공고에 반드시 적어야 하므로
    (지침 3조 2항) 관련 문장이 없거나 모두 제한이 아니면 가능이다. 중소기업 제한도 공고에 적혀 있을 때만 걸린다.
    '중소기업만 참여'처럼 한정이 분명하면 불가-3. 확인서처럼 문맥이 필요한 문장은 근거 검증 Agent가 참가자격 조항과 함께 보고 판단한다."""
    signal, what = ABSENCE_SIGNAL[item], ABSENCE_TEXT[item]
    cands = restriction_candidates(item, docs)
    words = "·".join(f"'{w}'" for w in RESTRICTION_WORDS[item])
    where = "공고서·제안요청서" if any(d.ok and d.kind is AttachmentKind.RFP for d in docs) else "공고서"
    if not cands:
        ev = Evidence(source=EvidenceSource.NOTICE_DOC, label=f"{where} 전체 검색", verified=True)
        return Verdict.ELIGIBLE, f"{where} 전체에 {words} 문구가 없음 → {what} 없음 (코드 확인, {signal})", ev, signal
    hard = next((x for x in cands if has_hard_restriction(item, [x])), None)
    if hard is not None:
        ev = _candidate_evidence(hard, docs)
        if item is ConditionItem.SME_COMPETITION:
            return Verdict.INELIGIBLE, "참여를 중소기업·소상공인으로 한정하는 문장 → LG CNS 참여 불가 (코드 확인, 불가-3)", ev, "불가-3"
        return Verdict.NEEDS_CHECK, f"{what} 표현이 있는 문장이 있어 확인 필요 (코드 확인)", ev, None
    if item is ConditionItem.SME_COMPETITION and _clause_mentions(item, docs) is False:
        # 참가 제한은 입찰참가자격 조항에 있어야 한다. 조항에 중소기업·소상공인이 없으면 구비서류 목록의 확인서(예시)는 제한이 아님
        ev = Evidence(source=EvidenceSource.NOTICE_DOC, label="입찰참가자격 조항 확인", verified=True)
        return (Verdict.ELIGIBLE, f"입찰참가자격 조항에 중소기업·소상공인 한정이 없음 → {what} 없음 "
                                  f"(다른 곳의 관련 문장 {len(cands)}개는 서류 목록·안내, 코드 확인, {signal})", ev, signal)
    if review is None:
        return Verdict.NEEDS_CHECK, f"{words} 문장 {len(cands)}개가 있으나 참여 제한인지 판단하지 못함", None, None
    if not review.restricted:
        ev = Evidence(source=EvidenceSource.NOTICE_DOC, label=f"관련 문장 {len(cands)}개 검토", verified=True)
        why = f": {review.reason}" if review.reason else ""
        return Verdict.ELIGIBLE, f"{words} 문장 {len(cands)}개를 검토했고 {what} 문장 없음 (근거 검증 Agent{why}, {signal})", ev, signal
    cand = next((x for x in cands if x.sid == review.sentence_id), None)
    if cand is None:
        return Verdict.NEEDS_CHECK, f"{what}으로 보이는 문장이 있음 (문장 번호 확인 불가)", None, None
    if not any(w in normalize(cand.text) for w in PARTICIPATION_WORDS):
        # 건강검진 실제 실행: '중소기업 생산자금 신용대출 안내'를 제한 문장으로 골랐다. 참여·자격과 무관한 문장은 제한 근거가 아님
        ev = Evidence(source=EvidenceSource.NOTICE_DOC, label=f"관련 문장 {len(cands)}개 검토", verified=True)
        return Verdict.ELIGIBLE, (f"{words} 문장 {len(cands)}개 중 참여·자격을 정하는 문장이 없음 "
                                  f"(근거 검증 Agent가 고른 [{cand.sid}]는 참여 자격과 무관한 안내 문장, {signal})"), ev, signal
    return Verdict.NEEDS_CHECK, f"{what}으로 보이는 문장이 있어 확인 필요 (근거 검증 Agent 판단)", _candidate_evidence(cand, docs), None


# G12 지역 제한: 원문 전체를 코드로 훑는다(R1 검색 상위 몇 개로 '있다/없다'를 정하지 않음).
# 소재지 표시어 + 지역명 + 위치 표현 + 대상이 200자 안에 차례로 나오면 지역 제한 문장으로 본다.
# 예) "본점소재지가 전라남도에 있는 업체", "주된 영업소가 순천시(관내)에 위치한 업체", "대구광역시 또는 경상북도에 소재하고 있는 업체"
# 앞뒤 60자 안에 가점·우대·공동수급·하도급·평가 같은 말이 있으면 참여 제한이 아니라 우대·구성 조건으로 보고 뺀다.
# 회사 소재지와 비교하지 않으므로 불가로 정하지 않고, 최종 '가능'만 '확인 필요'로 바꾼다.
REGION_LABEL = "지역 제한"
REGION_REASON = "LG CNS 사업장 소재지 확인 필요"
_REGION_PLACE = (r"(?:[가-힣]{1,10}(?:특별자치도|특별자치시|특별시|광역시|도|시|군|구)|수도권)(?:\s*\([^)]{0,40}\))?"
                 r"(?:\s*(?:또는|및|·|,)\s*[가-힣]{1,10}(?:특별자치도|광역시|도|시|군))?")
_REGION_SITE = r"(?:본점|본사|주된\s*(?:영업소|사무소)|사업장)"
REGION_RULE = re.compile(
    r"(?:" + _REGION_SITE + r"|소재지)[^。]{0,200}?" + _REGION_PLACE
    + r"\s*(?:에|내에)\s*(?:소재|있|위치|두|둔)[가-힣]*(?:\s*있는)?\s*(?:업체|자|사업자|기업)"
    # 지역명이 앞에 오는 형태: "전북특별자치도에 주된 영업소를 둔 업체"
    + r"|" + _REGION_PLACE + r"\s*(?:에|내에)\s*" + _REGION_SITE + r"\s*[을를]\s*(?:둔|두고\s*있는)\s*(?:업체|자|사업자|기업)")
REGION_EXCLUDE = re.compile(r"공동수급|구성원|가점|우대|하도급|배점|평가|부치는\s*경우")
REGION_EXCLUDE_WINDOW = 60


def region_restriction(docs: list[ParsedDocument]) -> Candidate | None:
    """공고서·제안요청서에서 지역 제한 문장(G12)을 찾는다. 쪽 단위로 보고, 인용은 원문 그대로(띄어쓰기만 하나로)."""
    for d in docs:
        if not d.ok or d.kind not in (AttachmentKind.NOTICE_DOC, AttachmentKind.RFP):
            continue
        for p in d.pages:
            text = " ".join(p.text.split())
            for m in REGION_RULE.finditer(text):
                near = text[max(0, m.start() - REGION_EXCLUDE_WINDOW):m.end() + REGION_EXCLUDE_WINDOW]
                if REGION_EXCLUDE.search(near):
                    continue
                return Candidate("R1", d.file_id, p.page, m.group(0).strip(), d.kind)
    return None


def _region_condition(cand: Candidate, docs: list[ParsedDocument]) -> Condition:
    ev = _candidate_evidence(cand, docs)
    return Condition(
        item=ConditionItem.OTHER, item_label=REGION_LABEL, screen_value=None, screen_text=None,
        doc_text=f"지역 제한 문장이 있음 → {REGION_REASON} (코드 확인)", verdict=Verdict.NEEDS_CHECK,
        match=compute_match(ConditionItem.OTHER, None, Verdict.NEEDS_CHECK, ev, docs), evidence=ev,
    )


def _candidate_evidence(cand: Candidate, docs: list[ParsedDocument]) -> Evidence:
    src = EvidenceSource.RFP if cand.kind is AttachmentKind.RFP else EvidenceSource.NOTICE_DOC
    doc = next((d for d in docs if d.file_id == cand.file_id), None)
    return Evidence(source=src, file_id=cand.file_id, page=cand.page, quote=cand.text,
                    label=evidence_label(src, cand.page, doc), verified=True)


def _screen_doc_conflict(
    c: DraftCondition, value: ScreenValue | None, verdict: Verdict, ev: Evidence | None, draft: EligibilityDraft
) -> bool:
    """팀 규칙: 원문에서 확인된 근거의 판정이 화면값이 뜻하는 판정과 다르면 사람 확인.

    대기업 참여제한은 SW 사업에만 걸리므로, SW가 아닌 사업의 화면 '아니오'는 본문과 다른 것으로 보지 않는다.
    """
    if verdict not in VERDICT_TEXT or ev is None or ev.source not in DOC_SOURCES or not ev.verified:
        return False
    if c.item is ConditionItem.LARGE_COMPANY and value is ScreenValue.NO and not draft.is_sw_project:
        return False
    implied = _screen_implied(c.item, value)
    return implied is not None and implied is not verdict


def _guard_condition(
    c: DraftCondition, ev: Evidence | None, draft: EligibilityDraft, request: AnalyzeRequest,
    failed_keys: set[str], docs: list[ParsedDocument] | None = None,
) -> tuple[Verdict, str | None]:
    """(최종 판정, 가드가 바꾼 이유)."""
    verdict = Verdict(c.verdict)
    codes = c.signal_codes
    doc_ok = ev is not None and ev.source in DOC_SOURCES and ev.verified

    if condition_key(c) in failed_keys:
        return Verdict.NEEDS_CHECK, "근거 검증 불일치"
    if any(s.startswith("보류") for s in codes):
        return Verdict.NEEDS_CHECK, None
    if any(s.startswith("가능") for s in codes) and any(s.startswith("불가") for s in codes):  # G4
        return Verdict.NEEDS_CHECK, "가능 신호와 불가 신호가 함께 있음 (보류-1)"
    if (
        c.item is ConditionItem.LARGE_COMPANY
        and request.notice.notice_kind is NoticeKind.SELF
        and not draft.rfp_checked
    ):  # G6: 판정 방향과 관계없이
        return Verdict.NEEDS_CHECK, "자체공고는 제안요청서로 SW 사업 여부를 확인해야 함"
    if verdict is Verdict.INELIGIBLE:
        other = [x for x in codes if SIGNAL_ITEMS.get(x, c.item) is not c.item]
        if other:  # 다른 조건의 신호 코드로 낸 불가
            return Verdict.NEEDS_CHECK, f"불가 판정의 신호 코드({', '.join(other)})가 이 조건의 것이 아님"
        if not doc_ok:  # G1
            return Verdict.NEEDS_CHECK, "불가 판정의 본문 근거가 확인되지 않음"
        if "불가-4" in codes and not (draft.requirement_clause_fully_parsed and draft.rfp_checked):  # G2
            return Verdict.NEEDS_CHECK, "불가-4는 참가자격 조항 전체와 제안요청서 확인이 필요함"
    if verdict is Verdict.ELIGIBLE:  # G3
        # 화면값이 '가능'을 뜻하고 문서 근거와 충돌하지 않으면 화면값이 근거다. LLM이 근거 칸을 비워도 인정한다
        screen_ok = (
            (ev is None or ev.source is EvidenceSource.SCREEN)
            and _screen_implied(c.item, screen_value(request, c.item)) is Verdict.ELIGIBLE
        )
        if is_absence_claim(c):  # G11: '제한 없음'은 Agent 말만 믿지 않고 아래 코드 확인(absence_outcome)으로 정한다
            return Verdict.NEEDS_CHECK, "제한 없음 판정은 공고서·제안요청서 전체로 다시 확인해야 함"
        if not (doc_ok or screen_ok):
            return Verdict.NEEDS_CHECK, "가능 판정의 근거가 확인되지 않음 (화면값과 어긋나거나 문서 근거 없음)"
    return verdict, None


def evidence_gaps(draft: EligibilityDraft, request: AnalyzeRequest) -> list[VerifyResult]:
    """가능·불가 판정인데 근거 출처가 없거나, 화면값이 뒷받침하지 않는 판정에 화면(SCREEN)을 근거로 든 행.
    화면값만으로 설명되는 '가능'과 공동수급은 제외한다.

    LLM이 근거 칸을 비우거나 모르는 출처를 쓴 경우로, 자격 판정을 다시 시키는 피드백으로 쓴다.
    """
    gaps = []
    for c in draft.conditions:
        if c.verdict not in VERDICT_TEXT or c.item is ConditionItem.JOINT_CONTRACT or code_judged(c, request):
            continue
        src = c.evidence.source if c.evidence is not None else None
        implied = _screen_implied(c.item, screen_value(request, c.item))
        # 화면값과 반대인 판정의 SCREEN 근거는 근거가 아니다(G3에서 확인 필요가 되므로 여기서 재작업을 시킨다)
        if src is not None and not (src is EvidenceSource.SCREEN and implied is not Verdict(c.verdict)):
            continue
        if Verdict(c.verdict) is Verdict.ELIGIBLE and implied is Verdict.ELIGIBLE:
            continue
        if is_absence_claim(c, draft):  # 없는 문장은 인용할 수 없으므로 재작업을 시키지 않는다
            continue
        gaps.append(VerifyResult(
            key=condition_key(c), result="INSUFFICIENT",
            reason="근거 누락: 가능·불가 판정에는 evidence가 필요함. 공고서·제안요청서 원문 인용"
                   "(source=NOTICE_DOC 또는 RFP, file_id, page, quote)을 채우고, 원문에서 찾을 수 없으면 NEEDS_CHECK로 낼 것",
        ))
    return gaps


def file_name_conflicts(request: AnalyzeRequest) -> list[Condition]:
    """화면 중기간경쟁제품 '아니오'인데 첨부 파일명에 '중기간'이 있는 경우."""
    if request.screen_values.sme_competition_product is not ScreenValue.NO:
        return []
    for a in request.attachments:
        if any(k in a.file_name for k in SME_FILE_KEYWORDS):
            return [
                Condition(
                    item=ConditionItem.SME_COMPETITION,
                    item_label=ITEM_LABELS[ConditionItem.SME_COMPETITION],
                    screen_value=ScreenValue.NO,
                    screen_text="아니오",
                    doc_text="첨부 파일명에 '중기간' 포함",
                    match=Match.MISMATCH,
                    verdict=Verdict.NEEDS_CHECK,
                    evidence=Evidence(
                        source=EvidenceSource.FILE_NAME, file_id=a.file_id, quote=a.file_name,
                        label="첨부 파일명", verified=True,
                    ),
                )
            ]
    return []


def _overall(conditions: list[Condition]) -> Overall:  # G7
    verdicts = {c.verdict for c in conditions}
    if Verdict.INELIGIBLE in verdicts:
        return Overall.INELIGIBLE
    if Verdict.NEEDS_CHECK in verdicts or any(c.match is Match.UNVERIFIABLE for c in conditions):
        return Overall.NEEDS_CHECK
    return Overall.ELIGIBLE


def _fill_fixed_rows(conditions: list[Condition], overall: Overall, request: AnalyzeRequest) -> list[Condition]:
    """G8: 화면 고정 4행(대기업·업종·중기간·공동수급)을 항상 채운다."""
    present = {c.item for c in conditions}
    out = list(conditions)
    for item in FIXED_ITEMS:
        if item in present:
            continue
        value = screen_value(request, item)
        if overall is Overall.INELIGIBLE:
            verdict, ev, match = Verdict.SKIPPED, None, None
        elif overall is Overall.NEEDS_CHECK:
            verdict, ev, match = Verdict.PENDING, None, None
        elif item is ConditionItem.JOINT_CONTRACT:  # 공동수급은 참여 자격을 막지 않음
            verdict, ev, match = Verdict.ELIGIBLE, None, None
        elif _screen_implied(item, value) is Verdict.ELIGIBLE:
            verdict = Verdict.ELIGIBLE
            ev = Evidence(source=EvidenceSource.SCREEN, label="상세 화면", verified=True)
            match = Match.MATCH
        else:  # 화면값이 '불가'를 뜻하거나 판단할 수 없음 → 사람 확인
            verdict, ev, match = Verdict.NEEDS_CHECK, None, Match.MISMATCH
        out.append(
            Condition(
                item=item, item_label=ITEM_LABELS[item], screen_value=value,
                screen_text=screen_text(request, value), match=match, verdict=verdict, evidence=ev,
                doc_text="AI가 이 항목을 판정하지 않았고 화면값만으로도 판단할 수 없음"
                if verdict is Verdict.NEEDS_CHECK else None,
            )
        )
    order = {item: i for i, item in enumerate(FIXED_ITEMS)}
    return sorted(out, key=lambda c: order.get(c.item, len(order)))


def _with_skips(conditions: list[Condition], overall: Overall) -> list[Condition]:
    """불가로 끝나면 판정 안 된 행은 SKIPPED, 확인 필요면 PENDING."""
    if overall is Overall.ELIGIBLE:
        return conditions
    fill = Verdict.SKIPPED if overall is Overall.INELIGIBLE else Verdict.PENDING
    return [c.model_copy(update={"verdict": fill}) if c.verdict is Verdict.PENDING else c for c in conditions]


def finalize_eligibility(
    conditions: list[Condition], request: AnalyzeRequest, notes: dict[str, str], mismatched: set[str] = frozenset(),
    reasons: dict[str, str] | None = None,
) -> Eligibility:
    """reasons: 확인 필요 행의 근거 요약 문장을 행 이름별로 직접 줄 때(기본은 불일치·근거 부족 문장)."""
    filled = _fill_fixed_rows(conditions, _overall(conditions), request)
    overall = _overall(filled)
    conditions = _with_skips(filled, overall)
    early, waiting = None, None
    if overall is Overall.INELIGIBLE:
        bad = next(c for c in conditions if c.verdict is Verdict.INELIGIBLE)
        q = bad.evidence.quote if bad.evidence else None
        quote = f' "{q}"' if q and q != bad.doc_text else ""
        early = f"참여 불가. {bad.item_label}: {bad.doc_text or ''} ({bad.evidence.label if bad.evidence else ''}{quote})".strip()
    elif overall is Overall.NEEDS_CHECK:
        # 근거 요약 칸용 짧은 문장. 무엇이 다른지·왜 부족한지는 각 행의 doc_text에 있다
        parts = []
        for c in conditions:
            if c.match is Match.UNVERIFIABLE:
                parts.append(f"{c.item_label}: {UNREADABLE_REASON}")
            elif c.verdict is Verdict.NEEDS_CHECK:
                reason = (reasons or {}).get(c.item_label) or (MISMATCH_REASON if c.item_label in mismatched else INSUFFICIENT_REASON)
                parts.append(f"{c.item_label}: {reason}")
        waiting = " / ".join(parts)
    return Eligibility(overall=overall, early_exit_reason=early, waiting_reason=waiting, conditions=conditions)


def code_judged(c: DraftCondition, request: AnalyzeRequest) -> bool:
    """서버가 코드로 판정해 보낸 행(업종제한). LLM 출력은 버린다."""
    return c.item is ConditionItem.INDUSTRY and request.industry_check is not None


def _industry_condition(request: AnalyzeRequest, docs: list[ParsedDocument]) -> Condition:
    check, value = request.industry_check, screen_value(request, ConditionItem.INDUSTRY)
    return Condition(
        item=ConditionItem.INDUSTRY, item_label=ITEM_LABELS[ConditionItem.INDUSTRY], screen_value=value,
        screen_text=screen_text(request, value), doc_text=check.reason, verdict=check.verdict,
        match=compute_match(ConditionItem.INDUSTRY, value, check.verdict, INDUSTRY_EVIDENCE, docs),
        evidence=INDUSTRY_EVIDENCE,
    )


def apply_eligibility_guards(
    draft: EligibilityDraft, *, request: AnalyzeRequest, docs: list[ParsedDocument], failed_keys: set[str],
    restriction_review: dict[ConditionItem, RestrictionResult] | None = None,
) -> Eligibility:
    # 제안요청서를 실제로 파싱하지 못했으면 LLM의 rfp_checked=true를 믿지 않는다 (G2·G6 기준)
    rfp_parsed = any(d.ok and d.kind is AttachmentKind.RFP for d in docs)
    if draft.rfp_checked and not rfp_parsed:
        log.info("[%s] 가드: 제안요청서를 파싱하지 못해 LLM의 rfp_checked=true를 무시", request.notice_id)
        draft = draft.model_copy(update={"rfp_checked": False})
    conditions: list[Condition] = []
    notes: dict[str, str] = {}
    mismatched: set[str] = set()  # 화면값과 본문(또는 첨부 파일명)이 다른 행
    for c in draft.conditions:
        if code_judged(c, request):
            continue
        ev = to_evidence(c.evidence, docs)
        ruled = _decision_rule(c, ev, request)
        if ruled is not None:
            verdict, ev, note = ruled
        else:
            verdict, note = _guard_condition(c, ev, draft, request, failed_keys, docs)
        if verdict.value != c.verdict or note:
            log.info("[%s] 가드%s: %s %s → %s (%s)", request.notice_id, "(결정 규칙)" if ruled else "",
                     c.item.value, c.verdict, verdict.value, note or "근거를 화면값으로 대체")
        label = c.item_label if c.item is ConditionItem.OTHER and c.item_label else ITEM_LABELS.get(c.item, c.item_label or "기타 자격")
        value = screen_value(request, c.item)
        doc_backed = ev is not None and ev.source in DOC_SOURCES and ev.verified
        if ruled is None and verdict is Verdict.ELIGIBLE and not doc_backed and _screen_implied(c.item, value) is Verdict.ELIGIBLE:
            if ev is None or ev.source is not EvidenceSource.SCREEN:
                log.info("[%s] 가드: %s 근거 없음 → 화면값(%s)을 근거로 채움", request.notice_id, c.item.value, SCREEN_TEXT[value])
            ev = SCREEN_EVIDENCE
        if ruled is None and _screen_doc_conflict(c, value, verdict, ev, draft):
            # 자격확인_2026 주의 1: 문서의 입찰 참가자격 조항이 화면 칸보다 우선. 원문 대조·근거 검증을 통과한
            # 공고서 판정을 그대로 두고, 화면과 다르다는 사실만 기록한다 (2026-10-17, 사람 확인으로 넘기던 규칙 삭제)
            log.info("[%s] 가드: %s 화면값(%s)과 공고서 본문(%s)이 다름 → 공고서 우선", request.notice_id, c.item.value,
                     SCREEN_TEXT[value], VERDICT_TEXT[verdict])
        if verdict is Verdict.NEEDS_CHECK and absence_applicable(c, value, docs):
            out, text, aev, sig = absence_outcome(c.item, docs, (restriction_review or {}).get(c.item))
            if out is Verdict.ELIGIBLE and (Verdict(c.verdict) is Verdict.INELIGIBLE or condition_key(c) in failed_keys):
                out = Verdict.NEEDS_CHECK  # Agent가 불가로 본 행을 코드가 '가능'으로 뒤집지는 않는다
                text = f"Agent는 불가로 판단했으나 근거를 확인하지 못함 ({text})"
            log.info("[%s] 가드(제한 문장 확인): %s → %s (%s)", request.notice_id, c.item.value, VERDICT_TEXT.get(out, "확인 필요"), text)
            if out is Verdict.NEEDS_CHECK:
                note, ev = text, aev or ev
            else:
                verdict, ev, note = out, aev, None
                c = c.model_copy(update={"signal_codes": [sig] if sig else c.signal_codes, "doc_text": text})
        if note:
            notes[label] = note
        conditions.append(
            Condition(
                item=c.item, item_label=label, screen_value=value, screen_text=screen_text(request, value),
                doc_text=note if ruled and note else display_doc_text(c, ev, verdict, note),
                match=compute_match(c.item, value, verdict, ev, docs), verdict=verdict,
                signal_code=", ".join(c.signal_codes) or None, evidence=ev,
            )
        )

    if request.industry_check is not None:
        conditions.append(_industry_condition(request, docs))
    for conflict in file_name_conflicts(request):
        existing = next((c for c in conditions if c.item is conflict.item), None)
        doc_backed = existing and existing.evidence and existing.evidence.source in DOC_SOURCES and existing.evidence.verified
        if not doc_backed:
            log.info("[%s] 가드: 화면 중기간 '아니오'인데 첨부 파일명에 '중기간' → 확인 필요", request.notice_id)
            conditions = [c for c in conditions if c.item is not conflict.item] + [conflict]
            notes[conflict.item_label] = "화면은 중기간경쟁제품 '아니오', 첨부 파일명은 '중기간'"
            mismatched.add(conflict.item_label)
    e = finalize_eligibility(conditions, request, notes, mismatched)
    if e.overall is Overall.ELIGIBLE:  # G12: 최종 '가능'일 때만. 불가·확인 필요는 그대로 둔다
        region = region_restriction(docs)
        if region is not None:
            log.info("[%s] 가드(지역 제한 문장): 가능 → 확인 필요 (%s p.%s) \"%s\"", request.notice_id, region.file_id,
                     region.page, region.text[:80])
            # 이미 채운 행(고정 4행 포함)은 그대로 두고 지역 제한 행만 더한다. Agent가 낸 지역 OTHER 행은 이 행으로 바꾼다
            kept = [c for c in e.conditions if not (c.item is ConditionItem.OTHER and "지역" in (c.item_label or ""))]
            e = finalize_eligibility(kept + [_region_condition(region, docs)], request, notes, mismatched,
                                     reasons={REGION_LABEL: REGION_REASON})
    return e


def no_documents_eligibility(request: AnalyzeRequest, docs: list[ParsedDocument]) -> Eligibility:
    """G5 / 보류-3: 공고서·제안요청서를 모두 받지 못함."""
    value = request.screen_values.large_company_allowed
    lc = Condition(
        item=ConditionItem.LARGE_COMPANY, item_label=ITEM_LABELS[ConditionItem.LARGE_COMPANY],
        screen_value=value, screen_text=screen_text(request, value),
        doc_text="공고서·제안요청서를 받지 못해 본문을 확인할 수 없음",
        match=Match.UNVERIFIABLE, verdict=Verdict.NEEDS_CHECK, signal_code="보류-3", evidence=None,
    )
    e = finalize_eligibility([lc], request, {})
    return e.model_copy(update={"waiting_reason": "공고서·제안요청서를 받지 못해 입찰 참가자격을 확인할 수 없음 (보류-3)"})
