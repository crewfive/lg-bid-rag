from __future__ import annotations

import re

from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from app.services.collector import (
    collect_real_notice_by_bid_no,
)
from app.services.history import (
    trace_business_chain,
)


# =========================================================
# 파일 경로
# =========================================================

BASE_DIR = (
    Path(__file__)
    .resolve()
    .parents[2]
)

DATA_DIR = (
    BASE_DIR
    / "data"
)

QUALIFICATION_FILE = (
    DATA_DIR
    / "자격확인_2026.xlsx"
)

SUITABILITY_FILE = (
    DATA_DIR
    / "기준표_2026.xlsx"
)


# =========================================================
# 공통 유틸
# =========================================================

def _clean(
    value: Any,
) -> Any:
    """
    Excel 셀 값을 간단히 정리한다.

    문자열:
        앞뒤 공백 제거

    None:
        그대로 None

    숫자:
        그대로 유지
    """

    if isinstance(value, str):
        value = value.strip()

        if value == "":
            return None

    return value


def _to_float(
    value: Any,
) -> float | None:
    """
    숫자형 값을 float으로 변환한다.
    """

    if value is None:
        return None

    try:
        return float(value)

    except (
        TypeError,
        ValueError,
    ):
        return None


def _yn_to_bool(
    value: Any,
) -> bool | None:
    """
    Y / N을 bool로 변환한다.
    """

    if value is None:
        return None

    text = str(value).strip().upper()

    if text == "Y":
        return True

    if text == "N":
        return False

    return None


def _parse_date(
    value: str | None,
) -> datetime | None:
    """
    YYYY-MM-DD 또는
    YYYY-MM-DD HH:MM:SS를 datetime으로 변환한다.
    """

    if not value:
        return None

    formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%Y%m%d%H%M",
        "%Y%m%d",
    ]

    for fmt in formats:

        try:
            return datetime.strptime(
                value.strip(),
                fmt,
            )

        except ValueError:
            continue

    return None


def _read_sheet_rows(
    path: Path,
    sheet_name: str,
) -> list[dict]:
    """
    Excel 시트를 읽어
    첫 번째 행을 헤더로 사용한
    dict 리스트로 반환한다.
    """

    if not path.exists():

        raise FileNotFoundError(
            f"데이터 파일을 찾을 수 없습니다: {path}"
        )

    workbook = load_workbook(
        filename=path,
        read_only=True,
        data_only=True,
    )

    try:

        if sheet_name not in workbook.sheetnames:

            raise ValueError(
                f"'{sheet_name}' 시트를 "
                f"찾을 수 없습니다."
            )

        sheet = workbook[
            sheet_name
        ]

        rows = list(
            sheet.iter_rows(
                values_only=True
            )
        )

        if not rows:
            return []

        headers = [
            _clean(value)
            for value in rows[0]
        ]

        results = []

        for row in rows[1:]:

            # 완전한 빈 행은 건너뜀
            if not any(
                value is not None
                for value in row
            ):
                continue

            item = {}

            for index, header in enumerate(
                headers
            ):

                if header is None:
                    continue

                value = (
                    row[index]
                    if index < len(row)
                    else None
                )

                item[str(header)] = (
                    _clean(value)
                )

            results.append(
                item
            )

        return results

    finally:
        workbook.close()


# =========================================================
# 자격 규칙
# =========================================================

@lru_cache(maxsize=1)
def load_qualification_rules() -> list[dict]:
    """
    자격확인_2026.xlsx
    '자격 규칙' 시트를 읽는다.

    실제 규칙:
        가능-1 ~ 가능-5
        불가-1 ~ 불가-4
        보류-1 ~ 보류-3
    """

    rows = _read_sheet_rows(
        QUALIFICATION_FILE,
        "자격 규칙",
    )

    rules = []

    for row in rows:

        group = row.get("묶음")
        code = row.get("코드")

        # 실제 규칙 행만 사용
        if group not in {
            "가능",
            "불가",
            "판단 보류",
        }:
            continue

        if not code:
            continue

        rules.append(
            {
                "group":
                    group,

                "code":
                    code,

                "signal":
                    row.get("신호"),

                "example":
                    row.get(
                        "예시 문장 / 값"
                    ),

                "examples_2026":
                    row.get(
                        "2026년 사례"
                    ),

                "example_count":
                    row.get(
                        "사례 수"
                    ),

                "source_dataset":
                    "자격확인_2026",

                "source_sheet":
                    "자격 규칙",
            }
        )

    return rules


# =========================================================
# 나라장터 공고 메타데이터
# =========================================================

@lru_cache(maxsize=256)
def _get_notice_metadata_cached(
    bid_no: str,
) -> dict:
    """
    과거 사례의 공고일과 business_id를
    나라장터에서 조회한다.

    반복 요청을 줄이기 위해 cache 사용.
    """

    try:

        notice = (
            collect_real_notice_by_bid_no(
                bid_no
            )
        )

    except Exception as e:

        return {
            "bid_no":
                bid_no,

            "notice_found":
                False,

            "notice_date":
                None,

            "business_id":
                None,

            "business_resolved":
                False,

            "error":
                str(e),
        }

    if notice is None:

        return {
            "bid_no":
                bid_no,

            "notice_found":
                False,

            "notice_date":
                None,

            "business_id":
                None,

            "business_resolved":
                False,

            "error":
                "공고를 찾지 못했습니다.",
        }

    try:

        business = (
            trace_business_chain(
                notice
            )
        )

        business_id = (
            business.get(
                "business_id"
            )
        )

        business_resolved = (
            business.get(
                "resolved",
                False,
            )
        )

        chain = (
            business.get(
                "chain",
                [],
            )
        )

    except Exception as e:

        business_id = (
            notice.bid_no
        )

        business_resolved = False

        chain = [
            notice.bid_no
        ]

        return {
            "bid_no":
                bid_no,

            "notice_found":
                True,

            "notice_date":
                notice.notice_date,

            "business_id":
                business_id,

            "business_resolved":
                business_resolved,

            "business_chain":
                chain,

            "error":
                str(e),
        }

    return {
        "bid_no":
            bid_no,

        "notice_found":
            True,

        "notice_date":
            notice.notice_date,

        "business_id":
            business_id,

        "business_resolved":
            business_resolved,

        "business_chain":
            chain,
    }


def get_notice_metadata(
    bid_no: str,
) -> dict:
    """
    외부에서 사용하는 공고 메타정보 함수.
    """

    return (
        _get_notice_metadata_cached(
            bid_no
        ).copy()
    )


# =========================================================
# 자격 사례 31건
# =========================================================

def _split_signals(
    value: str | None,
) -> list[str]:
    """
    '가능-1, 가능-2' 같은 값을
    리스트로 변환한다.
    """

    if not value:
        return []

    return [
        item.strip()
        for item
        in value.split(",")
        if item.strip()
    ]


def load_qualification_cases(
    enrich_metadata: bool = True,
) -> list[dict]:
    """
    자격확인_2026.xlsx
    '자격 사례' 시트를 읽는다.

    enrich_metadata=True이면
    나라장터를 조회해서:

        notice_date
        business_id
        business_chain

    을 추가한다.

    자격 사례의 case_date는
    해당 개별 공고의 공고일이다.
    """

    rows = _read_sheet_rows(
        QUALIFICATION_FILE,
        "자격 사례",
    )

    cases = []

    for row in rows:

        bid_no = row.get(
            "공고번호"
        )

        if not bid_no:
            continue

        case = {
            "case_type":
                "qualification",

            "business_no":
                row.get(
                    "사업번호"
                ),

            "business_name":
                row.get(
                    "사업명"
                ),

            "bid_no":
                str(bid_no),

            "notice_round":
                row.get(
                    "처음/재공고"
                ),

            "agency":
                row.get(
                    "수요기관"
                ),

            "amount_100m":
                _to_float(
                    row.get(
                        "사업금액(억)"
                    )
                ),

            "informatization":
                row.get(
                    "정보화사업"
                ),

            "middle_market_product":
                row.get(
                    "중기간경쟁제품"
                ),

            "large_company_exception":
    (
        row.get(
            "화면 대기업SW 참여제한 예외 여부"
        )
        or row.get(
            "대기업SW 참여제한 예외 여부"
        )
        or row.get(
            "대기업 참여 가능 표시"
        )
    ),

            "decision":
                row.get(
                    "판단"
                ),

            "signals":
                _split_signals(
                    row.get(
                        "적용한 신호"
                    )
                ),

            "evidence_location":
                row.get(
                    "근거 위치"
                ),

            "evidence_quote":
                row.get(
                    "근거 문장"
                ),

            "source_dataset":
                "자격확인_2026",

            "source_sheet":
                "자격 사례",
        }

        # --------------------------------
        # 실제 공고일 / business_id 조회
        # --------------------------------

        if enrich_metadata:

            metadata = (
                get_notice_metadata(
                    str(bid_no)
                )
            )

            case.update(
                {
                    "notice_date":
                        metadata.get(
                            "notice_date"
                        ),

                    # case_filter가 사용하는 날짜
                    "case_date":
                        metadata.get(
                            "notice_date"
                        ),

                    "business_id":
                        metadata.get(
                            "business_id"
                        ),

                    "business_resolved":
                        metadata.get(
                            "business_resolved",
                            False,
                        ),

                    "business_chain":
                        metadata.get(
                            "business_chain",
                            [],
                        ),

                    "notice_found":
                        metadata.get(
                            "notice_found",
                            False,
                        ),
                }
            )

            if metadata.get("error"):

                case[
                    "metadata_error"
                ] = metadata[
                    "error"
                ]

        else:

            case.update(
                {
                    "notice_date":
                        None,

                    "case_date":
                        None,

                    "business_id":
                        None,

                    "business_resolved":
                        False,

                    "business_chain":
                        [],
                }
            )

        cases.append(
            case
        )

    return cases


# =========================================================
# 적합도 기준
# =========================================================

def _parse_count_ratio(
    value: str | None,
) -> dict | None:
    """
    '4 / 13' 형식을
    count / total로 변환한다.
    """

    if not value:
        return None

    match = re.match(
        r"^\s*(\d+)\s*/\s*(\d+)\s*$",
        str(value),
    )

    if not match:
        return {
            "raw":
                str(value),
        }

    count = int(
        match.group(1)
    )

    total = int(
        match.group(2)
    )

    ratio = (
        count / total
        if total > 0
        else None
    )

    return {
        "count":
            count,

        "total":
            total,

        "ratio":
            ratio,

        "raw":
            str(value),
    }


@lru_cache(maxsize=1)
def load_suitability_criteria() -> list[dict]:
    """
    기준표_2026.xlsx
    '적합도 기준' 시트의
    실제 기준 행만 읽는다.
    """

    rows = _read_sheet_rows(
        SUITABILITY_FILE,
        "적합도 기준",
    )

    criteria = []

    for row in rows:

        name = row.get(
            "기준"
        )

        if not name:
            continue

        # 아래 설명 영역은 기준이 아님
        if name == "Agent가 지킬 것":
            continue

        # 숫자로 된 주의사항 행 제외
        if str(name).isdigit():
            continue

        bid_side = row.get(
            "LG가 응찰한 사업 중"
        )

        no_bid_side = row.get(
            "응찰 안 한 사업 중"
        )

        guide = row.get(
            "Agent가 쓰는 법"
        )

        # 실제 기준이 아닌 행 제거
        if (
            bid_side is None
            and no_bid_side is None
            and guide is None
        ):
            continue

        criteria.append(
            {
                "criterion":
                    name,

                "lg_bid":
                    _parse_count_ratio(
                        bid_side
                    ),

                "lg_not_bid":
                    _parse_count_ratio(
                        no_bid_side
                    ),

                "agent_guide":
                    guide,

                "source_dataset":
                    "기준표_2026",

                "source_sheet":
                    "적합도 기준",
            }
        )

    return criteria


# =========================================================
# 사업 사례의 '경과 (공고별)' 파싱
# =========================================================

PROGRESS_EVENT_PATTERN = re.compile(
    r"(?P<date>\d{4}-\d{2}-\d{2})"
    r"\s+"
    r"(?P<bid_no>R\d{2}BK\d+)"
    r"\s+"
    r"\[(?P<notice_type>[^\]]+)\]"
    r"\s*"
    r"(?P<result>.*?)"
    r"(?="
    r"\s*→\s*"
    r"\d{4}-\d{2}-\d{2}"
    r"|$"
    r")"
)


def parse_progress_history(
    value: str | None,
) -> list[dict]:
    """
    사업 사례의 '경과 (공고별)' 문자열을 파싱한다.

    예:

    2026-01-20 R26BK... [경쟁] 유찰()
    →
    2026-02-24 R26BK... [경쟁] 응찰 ...

    반환:

    [
        {
            "date": "2026-01-20",
            "bid_no": "...",
            "notice_type": "경쟁",
            "result": "유찰()"
        },
        ...
    ]
    """

    if not value:
        return []

    text = str(value).strip()

    events = []

    for match in (
        PROGRESS_EVENT_PATTERN
        .finditer(text)
    ):

        events.append(
            {
                "date":
                    match.group(
                        "date"
                    ).strip(),

                "bid_no":
                    match.group(
                        "bid_no"
                    ).strip(),

                "notice_type":
                    match.group(
                        "notice_type"
                    ).strip(),

                "result":
                    match.group(
                        "result"
                    ).strip(),
            }
        )

    return events


# =========================================================
# 사업 사례 business_id 계산
# =========================================================

def _resolve_business_from_events(
    events: list[dict],
) -> dict:
    """
    기준표의 한 행은 하나의 동일 사업 사례이다.

    따라서 경과에 기록된 가장 첫 공고번호를
    해당 사업의 canonical business_id로 사용한다.
    """

    if not events:

        return {
            "business_id":
                None,

            "business_resolved":
                False,

            "business_chain":
                [],

            "business_id_source":
                None,
        }

    bid_nos = [
        event.get("bid_no")
        for event in events
        if event.get("bid_no")
    ]

    if not bid_nos:

        return {
            "business_id":
                None,

            "business_resolved":
                False,

            "business_chain":
                [],

            "business_id_source":
                None,
        }

    return {
        # 기준표의 첫 공고를 사업 대표 ID로 사용
        "business_id":
            bid_nos[0],

        # 한 행 자체가 하나의 사업 묶음으로
        # 사람이 정리한 데이터이므로 확인됨
        "business_resolved":
            True,

        "business_chain":
            bid_nos,

        "business_id_source":
            "dataset_case_group",
    }

    # 가장 최근 이벤트부터 실제 체인 확인
    # 수의공고 → 재공고 → 최초공고 관계까지
    # 잡을 가능성이 높기 때문
    for event in reversed(
        events
    ):

        bid_no = event.get(
            "bid_no"
        )

        if not bid_no:
            continue

        metadata = (
            get_notice_metadata(
                bid_no
            )
        )

        if (
            metadata.get(
                "business_id"
            )
            and metadata.get(
                "business_resolved"
            )
        ):

            return {
                "business_id":
                    metadata[
                        "business_id"
                    ],

                "business_resolved":
                    True,

                "business_chain":
                    metadata.get(
                        "business_chain",
                        [],
                    ),

                "business_id_source":
                    "g2b_business_chain",
            }

    # --------------------------------
    # G2B 추적 실패 시
    # 데이터셋의 가장 오래된 공고번호 사용
    # --------------------------------

    first_event = events[0]

    return {
    "business_id":
        first_event.get(
            "bid_no"
        ),

    # 기준표의 한 행 자체가
    # 하나의 동일 사업 사례이므로
    # 데이터셋 기준으로 사업 묶음 확인 가능
    "business_resolved":
        True,

    "business_chain":
        [
            event.get(
                "bid_no"
            )
            for event
            in events
            if event.get(
                "bid_no"
            )
        ],

    "business_id_source":
        "dataset_case_group",
}


# =========================================================
# 적합도 사업 사례 18건
# =========================================================

def load_suitability_cases(
    enrich_business_id: bool = True,
) -> list[dict]:
    """
    기준표_2026.xlsx
    '사업 사례' 시트의 18개 사업을 읽는다.

    중요:
    적합도 사례에는 LG의 응찰/낙찰이라는
    사후 정보가 포함되어 있다.

    따라서 시간 누수 방지를 위해:

        first_notice_date
            = 해당 사업의 첫 공고일

        outcome_date
            = 경과에 기록된 가장 마지막 날짜

        case_date
            = outcome_date

    로 둔다.

    즉 새 공고를 2026년 시점에서
    백테스트할 경우,
    그 당시 아직 결과가 나오지 않은 사업은
    참고사례로 사용되지 않는다.
    """

    rows = _read_sheet_rows(
        SUITABILITY_FILE,
        "사업 사례",
    )

    cases = []

    for index, row in enumerate(
        rows,
        start=1,
    ):

        business_name = (
            row.get(
                "사업명"
            )
        )

        if not business_name:
            continue

        progress_text = (
            row.get(
                "경과 (공고별)"
            )
        )

        events = (
            parse_progress_history(
                progress_text
            )
        )

        # --------------------------------
        # 날짜 추출
        # --------------------------------

        valid_dates = []

        for event in events:

            parsed = _parse_date(
                event.get(
                    "date"
                )
            )

            if parsed:
                valid_dates.append(
                    parsed
                )

        if valid_dates:

            first_notice_dt = min(
                valid_dates
            )

            outcome_dt = max(
                valid_dates
            )

            first_notice_date = (
                first_notice_dt.strftime(
                    "%Y-%m-%d"
                )
            )

            outcome_date = (
                outcome_dt.strftime(
                    "%Y-%m-%d"
                )
            )

        else:

            first_notice_date = None
            outcome_date = None

        # --------------------------------
        # business_id 계산
        # --------------------------------

        if enrich_business_id:

            business_info = (
                _resolve_business_from_events(
                    events
                )
            )

        else:

            business_info = {
                "business_id":
                    (
                        events[0][
                            "bid_no"
                        ]
                        if events
                        else None
                    ),

                "business_resolved":
                    False,

                "business_chain":
                    [
                        event[
                            "bid_no"
                        ]
                        for event
                        in events
                    ],

                "business_id_source":
                    "dataset_only",
            }

        bid_nos = [
            event["bid_no"]
            for event in events
        ]

        # --------------------------------
        # 최종 사례
        # --------------------------------

        case = {
            "case_type":
                "suitability",

            "case_id":
                index,

            "business_name":
                business_name,

            "agency":
                row.get(
                    "수요기관"
                ),

            "item_name":
                row.get(
                    "세부품명"
                ),

            "amount_100m":
                _to_float(
                    row.get(
                        "사업금액(억)"
                    )
                ),

            "field":
                row.get(
                    "분야"
                ),

            "lg_result":
                row.get(
                    "LG 결과"
                ),

            "award_method":
                row.get(
                    "낙찰 방식"
                ),

            "winner":
                row.get(
                    "최종 낙찰자"
                ),

            "progress_text":
                progress_text,

            "events":
                events,

            "case_bid_nos":
                bid_nos,

            # 최초 사업 공고일
            "first_notice_date":
                first_notice_date,

            # 이 데이터셋에서 LG 결과를
            # 알 수 있게 된 보수적 시점
            "outcome_date":
                outcome_date,

            # case_filter가 사용하는 날짜
            #
            # 적합도 사례는 LG 결과라는
            # 사후정보가 있으므로
            # 최초 공고일이 아니라
            # 마지막 관측일을 사용한다.
            "case_date":
                outcome_date,

            "lg_bid":
                _yn_to_bool(
                    row.get(
                        "LG 응찰"
                    )
                ),

            "feature_judicial":
                _yn_to_bool(
                    row.get(
                        "사법·수사"
                    )
                ),

            "feature_ai":
                _yn_to_bool(
                    row.get(
                        "AI·지능형"
                    )
                ),

            "feature_isp_ismp":
                _yn_to_bool(
                    row.get(
                        "ISP·ISMP"
                    )
                ),

            "feature_non_sw":
                _yn_to_bool(
                    row.get(
                        "SW 아님"
                    )
                ),

            "business_id":
                business_info.get(
                    "business_id"
                ),

            "business_resolved":
                business_info.get(
                    "business_resolved",
                    False,
                ),

            "business_chain":
                business_info.get(
                    "business_chain",
                    [],
                ),

            "business_id_source":
                business_info.get(
                    "business_id_source"
                ),

            "source_dataset":
                "기준표_2026",

            "source_sheet":
                "사업 사례",
        }

        cases.append(
            case
        )

    return cases


# =========================================================
# CrewAI용 간소화 자료
# =========================================================

def get_qualification_reference_data(
    enrich_metadata: bool = True,
) -> dict:
    """
    자격 확인 Agent가 사용할
    규칙 + 사례 자료.
    """

    rules = (
        load_qualification_rules()
    )

    cases = (
        load_qualification_cases(
            enrich_metadata=
                enrich_metadata,
        )
    )

    return {
        "dataset":
            "qualification_2026",

        "rule_count":
            len(rules),

        "case_count":
            len(cases),

        "rules":
            rules,

        "cases":
            cases,
    }


def get_suitability_reference_data(
    enrich_business_id: bool = True,
) -> dict:
    """
    적합도 Agent가 사용할
    기준 + 사례 자료.
    """

    criteria = (
        load_suitability_criteria()
    )

    cases = (
        load_suitability_cases(
            enrich_business_id=
                enrich_business_id,
        )
    )

    return {
        "dataset":
            "suitability_2026",

        "criterion_count":
            len(criteria),

        "case_count":
            len(cases),

        "criteria":
            criteria,

        "cases":
            cases,
    }


# =========================================================
# 간단한 저장소 상태 확인
# =========================================================

def get_case_repository_summary() -> dict:
    """
    엑셀 파일이 정상적으로 읽히는지
    빠르게 확인하기 위한 요약.
    """

    qualification_rules = (
        load_qualification_rules()
    )

    # summary에서는 API를 31번 호출하지 않도록
    # metadata enrichment를 끈다.
    qualification_cases = (
        load_qualification_cases(
            enrich_metadata=False
        )
    )

    suitability_criteria = (
        load_suitability_criteria()
    )

    suitability_cases = (
        load_suitability_cases(
            enrich_business_id=False
        )
    )

    return {
        "qualification_file":
            str(
                QUALIFICATION_FILE
            ),

        "qualification_file_exists":
            QUALIFICATION_FILE.exists(),

        "qualification_rule_count":
            len(
                qualification_rules
            ),

        "qualification_case_count":
            len(
                qualification_cases
            ),

        "suitability_file":
            str(
                SUITABILITY_FILE
            ),

        "suitability_file_exists":
            SUITABILITY_FILE.exists(),

        "suitability_criterion_count":
            len(
                suitability_criteria
            ),

        "suitability_case_count":
            len(
                suitability_cases
            ),
    }
    