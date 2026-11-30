"""FastAPI 조회 API를 위한 Streamlit 클라이언트."""

import json
import os

import requests


API_BASE_URL = os.getenv("FASTAPI_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT_SECONDS = 10
COLLECTION_TIMEOUT_SECONDS = 120


class APIError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _request(
    method: str,
    path: str,
    params: dict | None = None,
    json_body: dict | None = None,
    timeout: int = TIMEOUT_SECONDS,
) -> dict:
    try:
        response = requests.request(
            method,
            f"{API_BASE_URL}{path}",
            params=params,
            json=json_body,
            timeout=timeout,
        )
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise APIError("Backend 서버에 연결할 수 없습니다.") from exc
    except requests.RequestException as exc:
        raise APIError(f"Backend 요청에 실패했습니다: {exc}") from exc

    if not response.ok:
        message = {
            404: "해당 공고의 분석 결과를 찾을 수 없습니다.",
            500: "분석 처리 중 오류가 발생했습니다.",
        }.get(response.status_code, f"Backend 요청에 실패했습니다. (HTTP {response.status_code})")
        try:
            payload = response.json()
            detail = payload.get("detail") if isinstance(payload, dict) else None
        except ValueError:
            detail = None
        if isinstance(detail, str):
            detail_text = detail
        elif detail is not None:
            detail_text = json.dumps(detail, ensure_ascii=False)
        else:
            detail_text = ""
        if detail_text and detail_text not in message:
            message = f"{message} {detail_text}"
        raise APIError(message, response.status_code)

    try:
        return response.json()
    except ValueError as exc:
        raise APIError("Backend 응답을 읽을 수 없습니다.") from exc


def _get(path: str, params: dict | None = None) -> dict:
    return _request("GET", path, params=params)


def _post(
    path: str,
    params: dict | None = None,
    json_body: dict | None = None,
    timeout: int = TIMEOUT_SECONDS,
) -> dict:
    return _request(
        "POST",
        path,
        params=params,
        json_body=json_body,
        timeout=timeout,
    )


def health_check() -> dict:
    return _get("/health")


def get_analysis_list(limit: int = 50, offset: int = 0) -> dict:
    return _get("/analysis/notices", {"limit": limit, "offset": offset})


def get_analysis(bid_no: str, bid_order: str = "000") -> dict:
    from urllib.parse import quote

    return _get(f"/analysis/notices/{quote(bid_no, safe='')}", {"bid_order": bid_order})


def run_collection_pipeline(
    begin_dt: str,
    end_dt: str,
    page_no: int = 1,
    num_of_rows: int = 10,
) -> dict:
    return _post(
        "/batch/pipeline/real",
        {
            "begin_dt": begin_dt,
            "end_dt": end_dt,
            "page_no": page_no,
            "num_of_rows": num_of_rows,
        },
        timeout=COLLECTION_TIMEOUT_SECONDS,
    )


def start_analysis(bid_no: str, mode: str = "OPERATION") -> dict:
    from urllib.parse import quote

    normalized_mode = str(mode).upper()
    if normalized_mode not in {"OPERATION", "EVALUATION"}:
        raise ValueError("mode는 OPERATION 또는 EVALUATION이어야 합니다.")

    return _post(
        f"/analysis/notices/{quote(bid_no, safe='')}",
        {"mode": normalized_mode},
    )


def submit_human_review(
    bid_no: str,
    bid_order: str,
    decision: str,
    reason: str,
    reviewer_note: str = "",
    reviewer: str = "",
) -> dict:
    from urllib.parse import quote

    normalized_decision = str(decision).lower()
    if normalized_decision not in {"continue", "hold", "exclude"}:
        raise ValueError("decision은 continue, hold, exclude 중 하나여야 합니다.")
    normalized_reason = str(reason).strip()
    if not normalized_reason:
        raise ValueError("판단 사유를 입력해주세요.")

    return _post(
        f"/analysis/notices/{quote(bid_no, safe='')}/human-review",
        {"bid_order": str(bid_order)},
        json_body={
            "decision": normalized_decision,
            "reason": normalized_reason,
            "reviewer": str(reviewer).strip() or None,
            "reviewer_note": str(reviewer_note).strip(),
        },
    )


def submit_final_decision(
    bid_no: str,
    bid_order: str,
    decision: str,
    reason: str,
    decided_by: str,
    reviewer_note: str = "",
) -> dict:
    """Submit the HITL ② decision. This is distinct from HITL ① human review."""
    from urllib.parse import quote

    normalized_decision = str(decision).strip().lower()
    if normalized_decision not in {"proceed", "hold", "exclude"}:
        raise ValueError("최종 결정은 진행, 보류, 제외 중 하나여야 합니다.")
    normalized_reason = str(reason).strip()
    normalized_decider = str(decided_by).strip()
    if not normalized_reason or not normalized_decider:
        raise ValueError("결정 사유와 결정 담당자를 입력해주세요.")

    return _post(
        f"/decision/notices/{quote(bid_no, safe='')}",
        {"bid_order": str(bid_order)},
        json_body={
            "decision": normalized_decision,
            "reason": normalized_reason,
            "decided_by": normalized_decider,
            "reviewer_note": str(reviewer_note).strip() or None,
        },
    )
