"""서버 데이터(PreparedNotice) → 에이전트 입력(AnalyzeRequest) 변환.

나라장터 조회 등 I/O는 하지 않는다. 필요한 조회 결과(사업 ID, 면허제한, 이전 공고 RFP,
관련 공고)는 호출하는 쪽(routers/agent_workflow.py)이 미리 구해서 넘긴다.
"""

import logging
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import PurePath

from contracts.schemas import (
    AnalyzeRequest,
    Attachment,
    FilterFlag,
    HumanReview,
    HumanVerdict,
    IndustryCheck,
    Mode,
    Notice as AgentNotice,
    NoticeKind,
    NoticeType,
    RelatedNotice,
    ScreenValue,
    ScreenValues,
    Status,
    Verdict,
)

from app.services.industry import compare_bid_industries
from app.schemas import (
    HumanReviewRequest,
    Notice,
    PreparedNotice,
)

KST = timezone(timedelta(hours=9))
log = logging.getLogger(__name__)


# --------------------------------
# 화면값 매핑
#
# '칸 없음', '값 없음', '확인 불가'를
# NO로 바꾸면 안 된다. (인터페이스 v1 4-2)
# --------------------------------

SCREEN_VALUE = {
    "예": ScreenValue.YES,
    "아니오": ScreenValue.NO,
    "칸 없음": ScreenValue.NO_FIELD,
    # 화면 조회 실패. 칸이 있는지 모르므로 '값 없음'으로 보낸다.
    "확인 불가": ScreenValue.EMPTY,
}

INFORMATIZATION_VALUE = {
    "예": ScreenValue.YES,
    "아니오": ScreenValue.NO,
    "값 없음": ScreenValue.EMPTY,
    "확인 불가": ScreenValue.EMPTY,
}

FLAG_MESSAGES = {
    "CHECK_INFORMATIZATION_CONTEXT":
        "정보화사업 칸이 '아니오'·값 없음·확인 불가 → 제안요청서로 SW 사업 여부 확인",
    "SCREEN_FIELD_UNCERTAIN":
        "나라장터 상세 화면 조회가 불완전함 (칸 없음 또는 조회 실패)",
    "CHECK_REBID_LARGE_COMPANY_EXCEPTION":
        "대기업 '아니오' + 정보화사업 '예' + 재공고 → 재발주 예외 여부 문서 확인",
    "CHECK_LARGE_COMPANY_RESTRICTION":
        "대기업 '아니오' + 정보화사업 불명확 → 대기업 참여제한 문서 확인",
}

# 분석 결과 상태 → 서버 Workflow 상태
WORKFLOW_STATUS = {
    Status.DONE: "completed",
    Status.WAITING_HUMAN: "human_review_required",
    Status.EARLY_EXIT: "stopped",
    Status.FAILED: "failed",
}

# 에이전트가 실행 중인 Workflow 상태 (같은 공고 동시 호출 금지)
RUNNING_WORKFLOW_STATUS = {
    "analyzing",
    "resumed",
    "reanalyzing",
}


def notice_id_for(
    bid_no: str,
    bid_order: str | None,
) -> str:
    """
    서버 저장 키(공고번호:차수)를
    에이전트의 notice_id로 그대로 쓴다.
    """

    return f"{bid_no}:{bid_order or '000'}"


def new_request_id(kind: str) -> str:

    return f"req_{kind}_{datetime.now(KST):%Y%m%d%H%M%S%f}"


def parse_g2b_datetime(
    value: str | None,
) -> datetime | None:
    """
    나라장터 일시 문자열을 KST datetime으로 바꾼다.
    예: 2026-10-01 08:36:49 / 2026-10-01 08:36 / 202610010836
    """

    if not value:
        return None

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y%m%d%H%M",
        "%Y%m%d",
    ):
        try:
            return datetime.strptime(
                value.strip(),
                fmt,
            ).replace(tzinfo=KST)

        except ValueError:
            continue

    return None


def map_notice_kind(
    prepared: PreparedNotice,
) -> NoticeKind:
    """
    조달청 공고(PPS) / 기관 자체공고(SELF)

    OpenAPI에 직접 구분값이 없어서
    자격확인_2026 '읽는 법'의 규칙을 쓴다:
    대기업 참여제한 예외 칸이 '칸 없음'이면
    기관이 직접 올린 자체공고.
    """

    if prepared.screen.large_company_allowed == "칸 없음":
        return NoticeKind.SELF

    return NoticeKind.PPS


def map_notice_type(
    notice: Notice,
) -> NoticeType:

    kind = notice.notice_kind or ""

    if notice.is_rebid or "재공고" in kind or "재입찰" in kind:
        return NoticeType.REISSUE

    if "변경" in kind or "정정" in kind:
        return NoticeType.CORRECTION

    return NoticeType.NEW


_HWP_EXTS = {".hwp", ".hwpx"}


def _stem(name: str) -> str:
    return unicodedata.normalize("NFC", PurePath(name).stem).strip()


def map_attachments(
    notice: Notice,
    fallback_rfp: dict | None = None,
    rfp_info: list[dict] | dict | None = None,
) -> list[Attachment]:
    """
    첨부 1~10을 f1~f10으로 넘긴다 (2026-11-29, 원본은 1~3).
    확장자를 뺀 이름이 같은 PDF와 HWP(hwp/hwpx)가 둘 다 있으면 HWP만 넘기고 PDF는 로그에 남긴다.

    fallback_rfp:
        현재 공고에 RFP가 없을 때
        resolve_document()가 찾은 이전 공고의 RFP.
        파일명에 출처를 붙여 함께 넘긴다.
    rfp_info:
        제안요청정보 파일 목록([{"file_id", "name", "url"}], API 첨부가 아님. app.services.rfp_info.load_rfp_info).
        dict 하나도 받는다. 설정 INCLUDE_RFP_INFO가 켜져 있을 때만 넣는다.
        file_id가 없으면 순서대로 rfp_info, rfp_info_2, … (2026-11-30)
    """

    files = [
        (f"f{i}", getattr(notice, f"file_{i}_name"), getattr(notice, f"file_{i}_url"))
        for i in range(1, 11)
    ]
    files = [(file_id, name, url) for file_id, name, url in files if name and url]

    hwp_stems = {_stem(name) for _, name, _ in files if PurePath(name).suffix.lower() in _HWP_EXTS}
    kept = []
    for file_id, name, url in files:
        if PurePath(name).suffix.lower() == ".pdf" and _stem(name) in hwp_stems:
            log.info("[%s] 같은 이름의 HWP가 있어 PDF를 넘기지 않음: %s %s", notice.bid_no, file_id, name)
            continue
        kept.append((file_id, name, url))

    attachments = [
        Attachment(
            file_id=file_id,
            file_name=name,
            url=url,
        )
        for file_id, name, url in kept
    ]

    if fallback_rfp and fallback_rfp.get("url"):
        attachments.append(
            Attachment(
                file_id="prev_rfp",
                file_name=(
                    f"[이전 공고 {fallback_rfp.get('source_bid_no')}] "
                    f"{fallback_rfp.get('name')}"
                ),
                url=fallback_rfp["url"],
            )
        )

    items = [rfp_info] if isinstance(rfp_info, dict) else list(rfp_info or [])
    items = [x for x in items if x and x.get("url") and x.get("name")]
    if items:
        from agent.config import get_settings

        if get_settings().include_rfp_info:
            for i, x in enumerate(items, 1):
                attachments.append(
                    Attachment(
                        file_id=x.get("file_id") or ("rfp_info" if i == 1 else f"rfp_info_{i}"),
                        file_name=x["name"],
                        url=x["url"],
                    )
                )

    return attachments


def map_industry_restriction(
    license_limits: list[dict] | None,
) -> tuple[ScreenValue, str | None]:
    """
    나라장터 면허제한정보 API 결과로
    업종제한 화면값을 만든다.

    제한이 있으면 '공고서참조'와 업종명 목록,
    조회하지 못했거나 없으면 '값 없음'
    (API에 없다고 제한이 없는 것은 아니므로 NO로 보내지 않음).
    """

    names = [
        str(item.get("lcnsLmtNm")).strip()
        for item in (license_limits or [])
        if item.get("lcnsLmtNm")
    ]

    if not names:
        return ScreenValue.EMPTY, None

    return ScreenValue.SEE_NOTICE, ", ".join(names)


def map_industry_check(
    notice: Notice,
    license_limits: list[dict] | None,
) -> IndustryCheck:
    """
    업종제한은 LLM에 맡기지 않고
    면허제한정보 API ↔ LG CNS 등록업종(공고일 기준) 대조로만 정한다.
    """

    if license_limits is None:
        return IndustryCheck(
            verdict=Verdict.NEEDS_CHECK,
            reason="면허제한정보 조회에 실패해 등록업종을 대조하지 못했습니다.",
        )

    if not license_limits:
        return IndustryCheck(
            verdict=Verdict.ELIGIBLE,
            reason="면허제한정보 API에 등록업종 조건이 없습니다.",
        )

    try:
        result = compare_bid_industries(
            bid_no=notice.bid_no,
            bid_order=notice.bid_order or "000",
            notice_date=notice.notice_date,
            limits=license_limits,
        )

    except Exception as e:
        return IndustryCheck(
            verdict=Verdict.NEEDS_CHECK,
            reason=f"등록업종 대조 중 오류가 발생했습니다: {e}",
        )

    verdict = {
        "satisfied": Verdict.ELIGIBLE,
        "not_satisfied": Verdict.INELIGIBLE,
    }.get(result["decision"], Verdict.NEEDS_CHECK)

    return IndustryCheck(
        verdict=verdict,
        reason=result["reason"],
    )


def map_filter_flags(
    flags: list[str],
) -> list[FilterFlag]:

    return [
        FilterFlag(
            code=code,
            message=FLAG_MESSAGES.get(code, code),
        )
        for code in flags
    ]


def build_analyze_request(
    prepared: PreparedNotice,
    *,
    request_id: str,
    mode: Mode = Mode.OPERATION,
    business_id: str | None = None,
    license_limits: list[dict] | None = None,
    fallback_rfp: dict | None = None,
    related_notices: list[RelatedNotice] | None = None,
    rfp_info: list[dict] | dict | None = None,
) -> AnalyzeRequest:
    """
    규칙 필터를 통과한 공고를 에이전트 입력으로 바꾼다.
    공고일을 알 수 없으면 ValueError.
    """

    notice = prepared.notice
    screen = prepared.screen

    posted_at = parse_g2b_datetime(
        notice.notice_date
    )

    if posted_at is None:
        raise ValueError(
            f"공고 게시일을 알 수 없습니다: {notice.notice_date!r}"
        )

    industry_value, industry_text = (
        map_industry_restriction(
            license_limits
        )
    )

    tech_price_ratio = (
        f"{notice.tech_eval_rate}:{notice.price_eval_rate}"
        if notice.tech_eval_rate and notice.price_eval_rate
        else None
    )

    return AnalyzeRequest(
        request_id=request_id,
        notice_id=notice_id_for(
            notice.bid_no,
            notice.bid_order,
        ),
        mode=mode,
        notice=AgentNotice(
            bid_no=notice.bid_no,
            bid_ord=notice.bid_order or "000",
            biz_no=business_id,
            name=notice.title,
            org=notice.notice_agency or notice.agency,
            demand_org=notice.agency,
            notice_kind=map_notice_kind(prepared),
            notice_type=map_notice_type(notice),
            contract_method=notice.contract_method,
            amount=notice.amount,
            vat=notice.vat,
            item_name=notice.classification_name,
            item_category=notice.classification_large,
            posted_at=posted_at,
            deadline_at=parse_g2b_datetime(
                notice.deadline
            ),
            source_url=notice.detail_url,
        ),
        screen_values=ScreenValues(
            large_company_allowed=SCREEN_VALUE[
                screen.large_company_allowed
            ],
            is_info_project=INFORMATIZATION_VALUE[
                notice.informatization
            ],
            sme_competition_product=SCREEN_VALUE[
                screen.middle_market_product
            ],
            industry_restriction=industry_value,
            industry_restriction_text=industry_text,
            # 공동수급은 서버가 아직 수집하지 않음
            joint_contract=ScreenValue.EMPTY,
            tech_price_ratio=tech_price_ratio,
        ),
        attachments=map_attachments(
            notice,
            fallback_rfp,
            rfp_info,
        ),
        filter_flags=map_filter_flags(
            prepared.filter.flags
        ),
        related_notices=related_notices or [],
        industry_check=map_industry_check(
            notice,
            license_limits,
        ),
    )


def related_notice_from_record(
    result_key: str,
    record: dict,
) -> RelatedNotice | None:
    """
    저장된 이전 공고의 분석 기록 → RelatedNotice.
    분석 요청이 없는 기록(공고일을 모름)은 None.
    """

    request = record.get("analyze_request")

    if not request:
        return None

    result = record.get("result") or {}
    eligibility = result.get("eligibility") or {}

    return RelatedNotice(
        notice_id=result_key,
        bid_no=request["notice"]["bid_no"],
        bid_ord=request["notice"].get("bid_ord") or "000",
        notice_type=request["notice"]["notice_type"],
        posted_at=request["notice"]["posted_at"],
        eligibility_overall=eligibility.get("overall"),
    )


def to_human_review(
    review: HumanReviewRequest,
    verdict: HumanVerdict,
) -> HumanReview:
    """
    서버 담당자 판정 → 에이전트 HumanReview
    (continue → ELIGIBLE, exclude → INELIGIBLE)
    """

    return HumanReview(
        verdict=verdict,
        reason=review.reason,
        reviewer=review.reviewer,
        reviewed_at=datetime.now(KST),
        supplement=review.reviewer_note,
    )
