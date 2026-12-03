import logging
from contextlib import asynccontextmanager
import os
from datetime import datetime

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse

from rag.common import chroma_client, chroma_path

from app.schemas import (
    PreparedNotice,
    QuoteVerifyRequest,
    FinalDecisionRequest,
)

from app.api_tags import (
    OPENAPI_TAGS,
    TAG_BATCH,
    TAG_DECISION,
    TAG_DEV,
    TAG_SYSTEM,
    TAG_TEST,
)

from app.routers.agent_workflow import (
    router as agent_workflow_router,
)

from app.services.collector import (
    collect_mock_notices,
    collect_real_notice_models,
    collect_real_notice_by_bid_no,
)

from app.services.pipeline import (
    prepare_notice,
    prepare_real_notice,
)

from app.services.screen import (
    get_mock_screen_fields,
    get_real_screen_fields,
)

from app.services.agent_payload import (
    build_agent_payload,
)

from app.services.history import (
    trace_previous_notice,
    trace_business_chain,
)

from app.services.document_reader import (
    read_notice_rfp,
    read_notice_rfp_structured,
    verify_quote,
)

from app.services.document_history import (
    find_document,
)

from app.services.industry import (
    get_bid_license_limits,
    compare_bid_industries,
)

from app.services.case_filter import (
    filter_reference_cases,
)

from app.services.case_repository import (
    get_case_repository_summary,
    load_qualification_cases,
    load_suitability_cases,
)

from app.services.agent_bridge import (
    KST,
)

from app.services.result_store import (
    init_result_store,
    get_agent_result,
    update_agent_result_fields,
    save_final_decision,
)

# --------------------------------
# 로그 설정
#
# uvicorn은 자기 로거만 설정하므로
# app·agent 로거가 콘솔에 보이도록 설정한다.
# LOG_LEVEL=DEBUG이면 점수 상세 JSON까지 출력
# --------------------------------

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.WARNING,
)

for _logger_name in ("app", "agent"):
    logging.getLogger(_logger_name).setLevel(
        os.getenv("LOG_LEVEL", "INFO").upper()
    )

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 분석은 스레드에서 돈다. chromadb는 같은 경로의 첫 초기화가 스레드끼리 겹치면 실패해
    # R1·R3가 RAG 없이 진행되므로, 요청을 받기 전에 한 번 열어 둔다(서버 연동 가이드 6-2)
    try:
        chroma_client(chroma_path("R1"))
    except Exception as exc:  # noqa: BLE001 RAG 설정이 없는 개발 환경에서도 서버는 뜬다
        logging.getLogger("app").warning("Chroma 미리 열기 실패, 분석 요청 때 다시 연다: %s", exc)
    yield


app = FastAPI(
    lifespan=lifespan,
    openapi_tags=OPENAPI_TAGS,
    title="LG CNS Bid Review Backend - Starter",
    version="0.2.0",
    description=(
        "나라장터 공고 수집·화면값 조회·"
        "규칙 기반 필터링과 에이전트(LangGraph) 1차 검토를 수행하는 FastAPI 서버"
    ),
)

init_result_store()




# --------------------------------
# 1. 서버 상태 확인
# --------------------------------

@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(
        url="/docs"
    )


@app.get(
    "/health",
    tags=[TAG_SYSTEM],
    summary="서버 상태 확인",
)
def health():
    return {
        "status": "ok"
    }


# --------------------------------
# 2. Mock 공고 수집
# --------------------------------

@app.post(
    "/batch/collect/mock",
    tags=[TAG_BATCH],
    summary="Mock 공고 수집",
)
def collect_mock():

    notices = collect_mock_notices()

    return {
        "count": len(notices),
        "notices": [
            notice.model_dump()
            for notice in notices
        ],
    }


# --------------------------------
# 3. 실제 나라장터 공고 수집
# --------------------------------

@app.post(
    "/batch/collect/real",
    tags=[TAG_BATCH],
    summary="나라장터 공고 수집 (기간)",
)
def collect_real(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
):
    """
    실제 나라장터 용역 공고를 수집한다.

    begin_dt / end_dt 형식:
    YYYYMMDDHHMM

    예:
    202610010000
    202610012359
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    return {
        "count": len(notices),
        "notices": [
            notice.model_dump()
            for notice in notices
        ],
    }


# --------------------------------
# 4. Mock 화면값 조회
# --------------------------------

@app.get(
    "/test/notices/{bid_no}/screen",
    tags=[TAG_TEST],
    summary="Mock 화면값 조회",
)
def read_mock_screen(
    bid_no: str,
):
    return get_mock_screen_fields(
        bid_no
    )


# --------------------------------
# 5. 실제 나라장터 화면값 조회
# --------------------------------

@app.get(
    "/dev/notices/{bid_no}/screen",
    tags=[TAG_DEV],
    summary="나라장터 상세 화면값 조회",
)
def read_real_screen(
    bid_no: str,
    bid_order: str = "000",
):
    return get_real_screen_fields(
        bid_no,
        bid_order,
    )


# --------------------------------
# 6. 이전 공고 추적
# --------------------------------

@app.get(
    "/dev/notices/{bid_no}/history",
    tags=[TAG_DEV],
    summary="이전 공고 추적 (1단계)",
)
def read_notice_history(
    bid_no: str,
):

    notice = collect_real_notice_by_bid_no(
        bid_no
    )

    if notice is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    return {
        "current_notice": {
            "bid_no":
                notice.bid_no,

            "title":
                notice.title,

            "notice_type":
                notice.notice_type,

            "contract_method":
                notice.contract_method,

            "previous_bid_no":
                notice.previous_bid_no,
        },

        "previous_notice":
            trace_previous_notice(
                notice
            ),
    }
    
@app.get(
    "/dev/notices/{bid_no}/business-id",
    tags=[TAG_DEV],
    summary="같은 사업 공고 묶음(business_id) 추적",
)
def read_business_id(
    bid_no: str,
):
    """
    현재 공고에서 이전 공고를 계속 추적하여
    같은 사업의 business_id를 확인한다.
    """

    notice = collect_real_notice_by_bid_no(
        bid_no
    )

    if notice is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    result = trace_business_chain(
        notice
    )

    return {
        "bid_no": notice.bid_no,
        "title": notice.title,
        "notice_kind": notice.notice_kind,
        "previous_bid_no":
            notice.previous_bid_no,

        "business_id":
            result["business_id"],

        "resolved":
            result["resolved"],

        "root_bid_no":
            result["root_bid_no"],

        "chain":
            result["chain"],

        "depth":
            result["depth"],

        "reason":
            result["reason"],

        **(
            {
                "loop_bid_no":
                    result["loop_bid_no"]
            }
            if result.get("loop_bid_no")
            else {}
        ),

        **(
            {
                "error":
                    result["error"]
            }
            if result.get("error")
            else {}
        ),
    }


# --------------------------------
# 7. RFP 실제 텍스트 읽기
# --------------------------------

@app.get(
    "/dev/notices/{bid_no}/rfp-text",
    tags=[TAG_DEV],
    summary="RFP 본문 텍스트 조회",
)
def read_real_rfp(
    bid_no: str,
    max_chars: int = 20000,
):

    notice = collect_real_notice_by_bid_no(
        bid_no
    )

    if notice is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    result = read_notice_rfp(
        notice
    )

    # Swagger 확인용으로
    # 너무 긴 본문은 일부만 표시
    if (
        result.get("success")
        and max_chars > 0
    ):

        full_text = result.get(
            "text",
            "",
        )

        result["text"] = (
            full_text[:max_chars]
        )

        result["truncated"] = (
            len(full_text)
            > max_chars
        )

    return {
        "bid_no":
            notice.bid_no,

        "title":
            notice.title,

        "rfp":
            result,
    }


# --------------------------------
# 8. RFP 페이지 / 구간 구조 조회
# --------------------------------

@app.get(
    "/dev/notices/{bid_no}/rfp-structure",
    tags=[TAG_DEV],
    summary="RFP 쪽·구간 구조 조회",
)
def read_real_rfp_structure(
    bid_no: str,
    max_units: int = 5,
):

    notice = collect_real_notice_by_bid_no(
        bid_no
    )

    if notice is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    result = (
        read_notice_rfp_structured(
            notice
        )
    )

    # Swagger에 너무 많은 본문이
    # 출력되는 것을 방지
    if result.get("success"):

        units = result.get(
            "units",
            [],
        )

        result["units"] = (
            units[:max_units]
        )

        result["units_truncated"] = (
            len(units)
            > max_units
        )

        full_text = result.get(
            "text",
            "",
        )

        result["text"] = (
            full_text[:5000]
        )

        result["text_truncated"] = (
            len(full_text)
            > 5000
        )

    return {
        "bid_no":
            notice.bid_no,

        "title":
            notice.title,

        "rfp":
            result,
    }

# --------------------------------
# 등록업종 / 면허 제한 원본 조회
# --------------------------------

@app.get(
    "/dev/notices/{bid_no}/industry",
    tags=[TAG_DEV],
    summary="면허제한(등록업종) 원본 조회",
)
def read_bid_industry(
    bid_no: str,
    bid_order: str = "000",
):

    try:
        limits = get_bid_license_limits(
            bid_no=bid_no,
            bid_order=bid_order,
        )

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e),
        )

    return {
        "bid_no": bid_no,
        "bid_order": bid_order,
        "count": len(limits),
        "license_limits": limits,
    }

# --------------------------------
# 공고 요구업종 ↔ LG CNS 등록업종 비교
# --------------------------------

@app.get(
    "/dev/notices/{bid_no}/industry-check",
    tags=[TAG_DEV],
    summary="공고 요구 업종 ↔ LG CNS 등록 업종 비교",
)
def check_bid_industry(
    bid_no: str,
):

    notice = collect_real_notice_by_bid_no(
        bid_no
    )

    if notice is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    try:
        result = compare_bid_industries(
            bid_no=notice.bid_no,
            bid_order=notice.bid_order or "000",
            notice_date=notice.notice_date,
        )

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e),
        )

    return result
# --------------------------------
# 9. RFP 인용문 원문 검증
# --------------------------------

@app.post(
    "/dev/notices/{bid_no}/verify-quote",
    tags=[TAG_DEV],
    summary="RFP 인용문 원문 검증",
)
def verify_real_rfp_quote(
    bid_no: str,
    request: QuoteVerifyRequest,
):

    notice = collect_real_notice_by_bid_no(
        bid_no
    )

    if notice is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    document = (
        read_notice_rfp_structured(
            notice
        )
    )

    if not document.get(
        "success"
    ):
        raise HTTPException(
            status_code=422,
            detail=document.get(
                "error",
                "RFP를 읽을 수 없습니다.",
            ),
        )

    verification = verify_quote(
        document,
        request.quote,
    )

    return {
        "bid_no":
            notice.bid_no,

        "title":
            notice.title,

        "document_source": {
            "source_bid_no":
                document.get(
                    "source_bid_no"
                ),

            "source_relation":
                document.get(
                    "source_relation"
                ),

            "version_index":
                document.get(
                    "version_index"
                ),

            "filename":
                document.get(
                    "filename"
                ),
        },

        "verification":
            verification,
    }
    
# --------------------------------
# 테스트용:
# 현재 RFP 없음 + 이전 공고 RFP 있음 사례 찾기
# --------------------------------

@app.get(
    "/test/find-previous-rfp-case",
    tags=[TAG_TEST],
    summary="현재 RFP 없음 + 이전 공고 RFP 있음 사례 찾기",
)
def find_previous_rfp_case(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 50,
):
    """
    현재 공고에는 RFP가 없지만
    이전 공고에는 RFP가 존재하는
    실제 사례를 찾는다.
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    checked = 0

    for notice in notices:

        # 이전 공고번호가 없으면 대상 아님
        if not notice.previous_bid_no:
            continue

        checked += 1

        # 현재 공고에 이미 RFP가 있으면 대상 아님
        current_rfp = find_document(
            notice,
            "rfp",
        )

        if current_rfp is not None:
            continue

        # 이전 공고 실제 조회
        previous = (
            collect_real_notice_by_bid_no(
                notice.previous_bid_no
            )
        )

        if previous is None:
            continue

        # 이전 공고의 RFP 확인
        previous_rfp = find_document(
            previous,
            "rfp",
        )

        if previous_rfp is None:
            continue

        # 원하는 사례 발견
        return {
            "found": True,

            "current_notice": {
                "bid_no":
                    notice.bid_no,

                "title":
                    notice.title,

                "previous_bid_no":
                    notice.previous_bid_no,

                "current_rfp":
                    None,
            },

            "previous_notice": {
                "bid_no":
                    previous.bid_no,

                "title":
                    previous.title,

                "previous_rfp":
                    previous_rfp,
            },

            "checked_rebid_count":
                checked,
        }

    return {
        "found": False,
        "checked_rebid_count": checked,
        "message": (
            "해당 조회 범위에서는 "
            "현재 RFP는 없고 이전 공고에는 "
            "RFP가 있는 사례를 찾지 못했습니다."
        ),
    }

@app.get(
    "/test/find-service-industry-case",
    tags=[TAG_TEST],
    summary="등록업종 제한이 있는 용역 공고 찾기",
)
def find_service_industry_case(
    begin_dt: str = "202610010000",
    end_dt: str = "202610072359",
    page_no: int = 1,
    num_of_rows: int = 30,
    max_checks: int = 30,
):
    """
    용역 공고 중 면허제한/등록업종 정보가
    실제로 존재하는 공고를 찾아 테스트한다.
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    checked = 0

    for notice in notices:

        if checked >= max_checks:
            break

        checked += 1

        bid_order = (
            notice.bid_order
            or "000"
        )

        try:
            limits = get_bid_license_limits(
                bid_no=notice.bid_no,
                bid_order=bid_order,
            )

        except Exception:
            continue

        if limits:
            return {
                "found": True,
                "checked": checked,
                "bid_no": notice.bid_no,
                "bid_order": bid_order,
                "title": notice.title,
                "agency": notice.agency,
                "notice_date": notice.notice_date,
                "license_count": len(limits),
                "license_limits": limits,
            }

    return {
        "found": False,
        "checked": checked,
        "message":
            "조회 범위에서 등록업종 제한정보가 있는 "
            "용역 공고를 찾지 못했습니다.",
    }
    
@app.get(
    "/test/case-filter/{bid_no}",
    tags=[TAG_TEST],
    summary="사례 누출 방지 필터 테스트 (고정 사례)",
)
def test_case_filter(
    bid_no: str,
):
    """
    동일사업 및 미래데이터 제외 로직 테스트
    """

    notice = (
        collect_real_notice_by_bid_no(
            bid_no
        )
    )

    if notice is None:

        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    # --------------------------------
    # 테스트 사례
    # --------------------------------

    cases = [
        {
            # 현재 공고의 이전 공고
            # → 같은 business_id이므로 제외 예상
            "bid_no":
                "R26BK01730997",

            "notice_date":
                "2026-09-01 10:00:00",

            "label":
                "같은 사업 테스트",
        },

        {
            # 다른 사업 + 과거
            # → 사용 가능 여부 확인용
            "bid_no":
                "R26BK01752067",

            "notice_date":
                "2026-09-01 10:00:00",

            "label":
                "다른 사업 과거 테스트",
        },

        {
            # 현재 공고 이후 날짜
            # → 미래 데이터 제외 예상
            "bid_no":
                "R26BK01752067",

            "notice_date":
                "2026-11-01 10:00:00",

            "label":
                "미래 데이터 테스트",
        },
    ]

    return filter_reference_cases(
        current_notice=notice,
        cases=cases,
    )
    
@app.get(
    "/test/case-repository",
    tags=[TAG_TEST],
    summary="자격확인·기준표 엑셀 로딩 확인",
)
def test_case_repository():
    """
    2026 자격/적합도 데이터셋 로딩 확인
    """

    return get_case_repository_summary()

@app.get(
    "/test/reference-cases/{bid_no}",
    tags=[TAG_TEST],
    summary="실제 사례 49건 누출 방지 결과 확인",
)
def test_reference_cases(
    bid_no: str,
):
    """
    실제 2026 자격 사례 31건과
    적합도 사례 18건에 대해

    1. 동일 business_id 제외
    2. 현재 공고 이후 데이터 제외

    를 테스트한다.
    """

    current_notice = (
        collect_real_notice_by_bid_no(
            bid_no
        )
    )

    if current_notice is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    # ====================================
    # 자격 사례 31건
    # ====================================

    qualification_cases = (
        load_qualification_cases(
            enrich_metadata=True
        )
    )

    qualification_result = (
    filter_reference_cases(
        current_notice=current_notice,
        cases=qualification_cases,
        mode="backtest",
    )
)

    # ====================================
    # 적합도 사업 사례 18건
    # ====================================

    suitability_cases = (
        load_suitability_cases(
            enrich_business_id=True
        )
    )

    suitability_result = (
    filter_reference_cases(
        current_notice=current_notice,
        cases=suitability_cases,
        mode="backtest",
    )
)

    # ====================================
    # 테스트 확인용 요약 결과
    # ====================================

    return {
        "current": {
            "bid_no":
                current_notice.bid_no,

            "title":
                current_notice.title,

            "notice_date":
                current_notice.notice_date,

            "business_id":
                qualification_result[
                    "current_business_id"
                ],
        },

        "qualification": {
            "input_count":
                qualification_result[
                    "input_case_count"
                ],

            "usable_count":
                qualification_result[
                    "usable_case_count"
                ],

            "excluded_count":
                qualification_result[
                    "excluded_case_count"
                ],

            "usable_cases": [
                {
                    "bid_no":
                        case.get(
                            "bid_no"
                        ),

                    "business_name":
                        case.get(
                            "business_name"
                        ),

                    "case_date":
                        case.get(
                            "case_date"
                        ),

                    "business_id":
                        case.get(
                            "business_id"
                        ),
                }
                for case
                in qualification_result[
                    "usable_cases"
                ]
            ],

            "excluded_cases": [
                {
                    "bid_no":
                        case.get(
                            "bid_no"
                        ),

                    "business_name":
                        case.get(
                            "business_name"
                        ),

                    "case_date":
                        case.get(
                            "case_date"
                        ),

                    "business_id":
                        case.get(
                            "business_id"
                        ),

                    "reason":
                        case.get(
                            "exclude_reason"
                        ),
                }
                for case
                in qualification_result[
                    "excluded_cases"
                ]
            ],
        },

        "suitability": {
            "input_count":
                suitability_result[
                    "input_case_count"
                ],

            "usable_count":
                suitability_result[
                    "usable_case_count"
                ],

            "excluded_count":
                suitability_result[
                    "excluded_case_count"
                ],

            "usable_cases": [
                {
                    "case_id":
                        case.get(
                            "case_id"
                        ),

                    "business_name":
                        case.get(
                            "business_name"
                        ),

                    "case_date":
                        case.get(
                            "case_date"
                        ),

                    "business_id":
                        case.get(
                            "business_id"
                        ),

                    "lg_result":
                        case.get(
                            "lg_result"
                        ),
                }
                for case
                in suitability_result[
                    "usable_cases"
                ]
            ],

            "excluded_cases": [
                {
                    "case_id":
                        case.get(
                            "case_id"
                        ),

                    "business_name":
                        case.get(
                            "business_name"
                        ),

                    "case_date":
                        case.get(
                            "case_date"
                        ),

                    "business_id":
                        case.get(
                            "business_id"
                        ),

                    "reason":
                        case.get(
                            "exclude_reason"
                        ),
                }
                for case
                in suitability_result[
                    "excluded_cases"
                ]
            ],
        },
    }
    
# --------------------------------
# 10. Mock 공고 Pipeline
# --------------------------------

@app.post(
    "/batch/notices/{bid_no}/prepare",
    tags=[TAG_BATCH],
    summary="Mock 공고 규칙 필터",
    response_model=PreparedNotice,
)
def prepare(
    bid_no: str,
):

    result = prepare_notice(
        bid_no
    )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="공고를 찾을 수 없습니다.",
        )

    return result


# --------------------------------
# 11. 실제 나라장터 Pipeline
# --------------------------------

@app.post(
    "/batch/pipeline/real",
    tags=[TAG_BATCH],
    summary="나라장터 수집 + 규칙 필터",
)
def run_real_pipeline(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 1,
):
    """
    실제 나라장터 공고를 수집한 뒤

    1차 필터
    → 필요 시 화면 조회
    → 2차 필터

    순서로 처리한다.
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    results = []

    for notice in notices:

        prepared = prepare_real_notice(
            notice
        )

        results.append(
            prepared.model_dump()
        )

    return {
        "count": len(results),
        "items": results,
    }


# --------------------------------
# 12. CrewAI 전달 대상 실제 공고
# --------------------------------

@app.post(
    "/batch/pipeline/real/agent-ready",
    tags=[TAG_BATCH],
    summary="규칙 필터 통과 공고 목록",
)
def get_agent_ready_notices(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
):
    """
    실제 나라장터 공고를 수집하고
    규칙 기반 필터링을 수행한 뒤,
    CrewAI 분석이 필요한 공고만 반환한다.

    agent_required == True 인 공고만 반환
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    agent_ready = []

    for notice in notices:

        prepared = prepare_real_notice(
            notice
        )

        if prepared.agent_required:

            agent_ready.append(
                prepared.model_dump()
            )

    return {
        "collected_count":
            len(notices),

        "agent_ready_count":
            len(agent_ready),

        "items":
            agent_ready,
    }


# --------------------------------
# 13. CrewAI 실제 입력용 JSON
# --------------------------------

@app.post(
    "/batch/pipeline/real/agent-input",
    tags=[TAG_BATCH],
    summary="에이전트 입력 JSON 미리보기 (구 형식, 분석에는 안 씀)",
)
def get_agent_input(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
):
    """
    실제 나라장터 공고를 수집하고
    필터링한 뒤,
    CrewAI가 바로 사용할 수 있는
    형태로 변환한다.

    agent_required == True인 공고만 반환한다.
    """

    notices = collect_real_notice_models(
        begin_dt=begin_dt,
        end_dt=end_dt,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    agent_items = []

    for notice in notices:

        prepared = prepare_real_notice(
            notice
        )

        if not prepared.agent_required:
            continue

        agent_payload = (
            build_agent_payload(
                prepared
            )
        )

        agent_items.append(
            agent_payload
        )

    return {
        "collected_count":
            len(notices),

        "agent_input_count":
            len(agent_items),

        "items":
            agent_items,
    }
    
# =========================================================
# 최종 Human 결정 저장
# =========================================================

@app.post(
    "/decision/notices/{bid_no}",
    tags=[TAG_DECISION],
    summary="담당자 최종 결정 저장",
)
def receive_final_decision(
    bid_no: str,
    decision: FinalDecisionRequest,
    bid_order: str = "000",
):
    """
    CrewAI 분석 및 1차 의견을 바탕으로
    담당자/팀장의 최종 결정을 저장한다.

    proceed
        → 정밀 검토 진행

    hold
        → 최종 판단 보류

    exclude
        → 최종 검토 대상에서 제외
    """

    # --------------------------------
    # 공고 + 차수 기준 Key
    # --------------------------------

    result_key = (
        f"{bid_no}:{bid_order}"
    )

    # --------------------------------
    # Agent 결과 존재 확인
    # --------------------------------

    agent_result = get_agent_result(
        result_key
    )

    if agent_result is None:
        raise HTTPException(
            status_code=404,
            detail=(
                "저장된 CrewAI 분석 결과를 "
                "찾을 수 없습니다."
            ),
        )

    # --------------------------------
    # 최종 결정 데이터 구성
    # --------------------------------

    decision_data = (
        decision.model_dump()
    )

    decision_data[
        "bid_no"
    ] = bid_no

    decision_data[
        "bid_order"
    ] = bid_order

    decision_data[
        "business_id"
    ] = agent_result.get(
        "business_id"
    )

    # 결정 시각 (KST)
    decision_data[
        "decided_at"
    ] = datetime.now(KST).isoformat()

    # --------------------------------
    # 최종 결정 저장
    # --------------------------------

    save_final_decision(
        result_key,
        decision_data,
    )

    # --------------------------------
    # 결정에 따른 최종 상태
    # --------------------------------

    if decision.decision == "proceed":

        workflow_status = (
            "final_proceed"
        )

        next_action = (
            "detailed_review"
        )

    elif decision.decision == "exclude":

        workflow_status = (
            "final_excluded"
        )

        next_action = (
            "stop"
        )

    else:

        workflow_status = (
            "final_hold"
        )

        next_action = (
            "wait"
        )

    # --------------------------------
    # Agent 결과의 Workflow 상태 갱신
    # --------------------------------

    update_agent_result_fields(
        result_key,
        workflow_status=workflow_status,
        next_stage=None,
    )

    # --------------------------------
    # 응답
    # --------------------------------

    return {
        "success": True,

        "message":
            "최종 Human 결정을 "
            "정상적으로 저장했습니다.",

        "result_key":
            result_key,

        "bid_no":
            bid_no,

        "bid_order":
            bid_order,

        "business_id":
            agent_result.get(
                "business_id"
            ),

        "final_decision":
            decision.decision,

        "decided_by":
            decision.decided_by,

        "decided_at":
            decision_data["decided_at"],

        "workflow_status":
            workflow_status,

        "next_action":
            next_action,
    }
# --------------------------------
# 14. Mock 통과 공고
# --------------------------------

@app.get(
    "/batch/notices/passed",
    tags=[TAG_BATCH],
    summary="Mock 규칙 필터 통과 공고",
)
def passed_notices():

    results = []

    for notice in collect_mock_notices():

        prepared = prepare_notice(
            notice.bid_no
        )

        if (
            prepared
            and
            prepared.filter.decision
            == "pass"
        ):
            results.append(
                prepared.model_dump()
            )

    return {
        "count": len(results),
        "items": results,
    }


# --------------------------------
# 에이전트 분석 API (MVP / 재분석 / 더미 공고)
#
# Swagger에서 '분석후결정' 묶음이
# 최종 결정 → 재분석 순서로 보이도록 마지막에 등록
# --------------------------------

app.include_router(
    agent_workflow_router
)
