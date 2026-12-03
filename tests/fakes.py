"""LLM 없이 Flow·서비스를 테스트하기 위한 가짜 Runner. fixture별 근거 문장은 실제 fixture 문서 문장."""

from __future__ import annotations

from agent.agents.eligibility.output import DraftCondition, EligibilityDraft
from agent.agents.evidence import DraftEvidence
from agent.agents.fitness.output import DraftCriterion, DraftQuestion, FitnessDraft, FitnessSummaryDraft
from agent.agents.matcher.output import MatchDraft, MatchItem
from agent.agents.requirements.output import DraftBudget, DraftText, RequirementsDraft
from agent.agents.verifier.output import RestrictionCheckDraft, RestrictionResult, VerificationDraft, VerifyResult
from contracts.schemas import AttachmentKind, ConditionItem, CriterionResult, EvidenceSource, FitnessOpinion

C = ConditionItem
DOC = EvidenceSource.NOTICE_DOC


def ev(page, quote, fid="f1", src=DOC):
    return DraftEvidence(source=src, file_id=fid, page=page, quote=quote)


ELIGIBILITY = {
    "fx_forecast_reissue": [
        DraftCondition(item=C.LARGE_COMPANY, verdict="ELIGIBLE", signal_codes=["가능-3"],
                       doc_text="재발주로 대기업 참여 가능",
                       evidence=ev(2, "소프트웨어사업자를 선정하지 못하여 다시 발주하는 경우로서")),
        DraftCondition(item=C.INDUSTRY, verdict="ELIGIBLE", doc_text="소프트웨어사업자 신고",
                       evidence=ev(3, "소프트웨어사업자(컴퓨터관련서비스사업, 업종코드 1468)로 신고한 자")),
        DraftCondition(item=C.JOINT_CONTRACT, verdict="ELIGIBLE", doc_text="공동이행 3개사 이내",
                       evidence=ev(3, "공동이행방식에 의한 공동수급을 허용하며")),
    ],
    "fx_edufine_pmo": [
        DraftCondition(item=C.LARGE_COMPANY, verdict="INELIGIBLE", signal_codes=["불가-2"],
                       doc_text="80억 미만, 매출 8천억 이상 대기업 참여 불가",
                       evidence=ev(3, "매출액 8천억원 이상인 대기업 소프트웨어 사업자는 본 입찰에 참여할 수 없으며")),
    ],
    "fx_kosaf_ismp": [
        DraftCondition(item=C.LARGE_COMPANY, verdict="ELIGIBLE", signal_codes=["가능-2"],
                       doc_text="48조 3항 예외인정 고시 사업",
                       evidence=ev(6, "상호출자제한 기업집단 소속회사를 포함한 모든 소프트웨어사업자의 참여가 가능합니다",
                                   fid="f2", src=EvidenceSource.RFP)),
        DraftCondition(item=C.INDUSTRY, verdict="ELIGIBLE", doc_text="소프트웨어사업자 신고",
                       evidence=ev(2, "소프트웨어사업자(업종코드 1468)로 신고한 자")),
        DraftCondition(item=C.SME_COMPETITION, verdict="ELIGIBLE", doc_text="참가자격에 중소기업 한정 조항 없음",
                       evidence=ev(6, "국가계약법 시행령 제12조에 따른 경쟁입찰 참가자격을 갖춘 자",
                                   fid="f2", src=EvidenceSource.RFP)),
    ],
    "fx_kimst_maint": [
        DraftCondition(item=C.LARGE_COMPANY, verdict="ELIGIBLE", signal_codes=["가능-1", "가능-2"],
                       doc_text="48조 3항 예외인정", evidence=ev(2, "모든 소프트웨어사업자가 입찰에 참여할 수 있습니다")),
        DraftCondition(item=C.SME_COMPETITION, verdict="ELIGIBLE", doc_text="화면 아니오",
                       evidence=DraftEvidence(source=EvidenceSource.SCREEN)),
    ],
    "fx_patent_research": [
        DraftCondition(item=C.LARGE_COMPANY, verdict="ELIGIBLE", signal_codes=["가능-5"],
                       doc_text="SW 사업 아님, 일반 자격만", evidence=ev(2, "학술·연구용역(업종코드 1169)으로 등록한 자")),
        DraftCondition(item=C.INDUSTRY, verdict="ELIGIBLE", doc_text="학술·연구용역 등록 (회사 등록 업종)",
                       evidence=ev(2, "학술·연구용역(업종코드 1169)으로 등록한 자")),
    ],
}
# 학술·연구용역은 SW 사업이 아님 (대기업 참여제한 대상 아님, 가능-5)
SW_PROJECT = {"fx_patent_research": False}
# 가짜 LLM이 충족으로 내는 기준. 공고 정보로 정해지는 기준(criteria_rules)은 코드 판정이 덮어쓰므로
# 실제로 반영되는 것은 'SW가 아닌 용역'(C3)과 금액이 없을 때의 금액 기준뿐이다
MET_CRITERIA = {
    FitnessOpinion.HIGH: {"C1", "C2", "C3", "C5"},
    FitnessOpinion.MEDIUM: {"C2", "C5"},
    FitnessOpinion.LOW: set(),
}
OPINION = {
    "fx_forecast_reissue": FitnessOpinion.HIGH,
    "fx_kosaf_ismp": FitnessOpinion.HIGH,
    "fx_kimst_maint": FitnessOpinion.MEDIUM,
    "fx_patent_research": FitnessOpinion.MEDIUM,
    "fx_edufine_pmo": FitnessOpinion.LOW,
}


class FakeRunner:
    def __init__(self, fixture_id, *, verify_fail_keys=(), verify_fail_times=0, raise_at=None,
                 fitness_opinion=None, no_bid_results=False):
        self.fixture_id = fixture_id
        self.verify_fail_keys = set(verify_fail_keys)
        self.verify_fail_left = verify_fail_times
        self.raise_at = raise_at
        self.opinion = FitnessOpinion(fitness_opinion) if fitness_opinion else OPINION[fixture_id]
        self.no_bid_results = no_bid_results
        self.calls: list[str] = []
        self.last_kwargs: dict[str, dict] = {}

    def _call(self, name, kwargs):
        self.calls.append(name)
        self.last_kwargs[name] = kwargs
        if self.raise_at == name:
            raise RuntimeError(f"{name} boom")

    def judge_eligibility(self, **kw):
        self._call("judge_eligibility", kw)
        return EligibilityDraft(conditions=ELIGIBILITY[self.fixture_id], is_sw_project=SW_PROJECT.get(self.fixture_id, True),
                                requirement_clause_fully_parsed=True, rfp_checked=True)

    def verify(self, *, items, context):
        self._call("verify", {"items": items, "context": context})
        fail = self.verify_fail_left > 0 and any(i.key in self.verify_fail_keys for i in items)
        if fail:
            self.verify_fail_left -= 1
        return VerificationDraft(results=[
            VerifyResult(key=i.key, result="MISMATCH" if fail and i.key in self.verify_fail_keys else "PASS",
                         reason="가짜 불일치" if fail else "")
            for i in items
        ])

    def check_restrictions(self, *, groups, clause=""):
        """가짜 판단: '참여할 수 없'·'만 참여'·'확인서' 문장이 있으면 제한."""
        self._call("check_restrictions", {"groups": groups, "clause": clause})
        out = []
        for item, rows in groups.items():
            hit = next((sid for sid, text in rows if any(k in text.replace(" ", "") for k in ("참여할수없", "만참여", "확인서"))), None)
            out.append(RestrictionResult(item=item, restricted=hit is not None, sentence_id=hit, reason="가짜"))
        return RestrictionCheckDraft(results=out)

    def analyze_requirements(self, *, docs, **kw):
        self._call("analyze_requirements", {"docs": docs, **kw})
        rfp = next(d for d in docs if d.ok and d.kind is AttachmentKind.RFP)
        page2 = rfp.page_text(2) or ""
        quote = page2.splitlines()[1][:20] if len(page2.splitlines()) > 1 else page2[:20]
        scope = DraftText(text="사업 범위 요약", evidence=DraftEvidence(source=EvidenceSource.RFP, file_id=rfp.file_id, page=2, quote=quote))
        nd = DraftText(text="기재 없음")
        return RequirementsDraft(scope=scope, period=nd, budget=DraftBudget(amount=1_000_000_000), staffing=nd,
                                 track_record=nd, evaluation=nd, cautions=nd, domains=[])

    def match_similar(self, *, candidates, **kw):
        self._call("match_similar", {"candidates": candidates, **kw})
        return MatchDraft(similar=[MatchItem(bid_no=c.bid_no, why_similar="가짜") for c in candidates[:2]])

    def review_fitness(self, **kw):
        self._call("review_fitness", kw)
        return FitnessDraft(
            opinion_summary="가짜 의견",
            criteria=[DraftCriterion(criterion_id=f"C{i}", basis="가짜",
                                     result=CriterionResult.MET if f"C{i}" in MET_CRITERIA[self.opinion] else CriterionResult.NOT_MET)
                      for i in range(1, 6)],
            questions=[DraftQuestion(question="가용 PM이 있는지", source_item="staffing")],
        )

    def summarize_fitness(self, **kw):
        self._call("summarize_fitness", kw)
        return FitnessSummaryDraft(summary=f"가짜 해석: 등급 {kw['grade']}")


def fake_for(fixture_id, **kw) -> FakeRunner:
    return FakeRunner(fixture_id, **kw)
