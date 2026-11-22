"""누출 방지 필터.

Chroma where 조건(build_where)과 BM25 후보 조건(build_predicate)을 같은 규칙 정의(_rules)에서 만든다.
필터는 검색 쿼리에 건다. 검색 결과를 나중에 거르지 않는다.

규칙
- 공통: known_at < target_posted_at
- EVALUATION: leak_fields_missing == False, business_group_id != target_business_group_id
- OPERATION: 날짜 조건만. 날짜가 없는 자료는 known_at=0이라 통과하고, 결과에 "날짜 미확인"을 표시한다.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Callable

from .errors import RetrievalError

MODES = ("EVALUATION", "OPERATION")

# 색인할 때 prepare_leak_metadata가 넣는 키. extra로 덮어쓸 수 없다.
LEAK_KEYS = (
    "posted_at",
    "known_at",
    "business_group_id",
    "leak_fields_missing",
    "known_at_missing",
)

_DATE_RE = re.compile(r"^(\d{4})[-./]?(\d{2})[-./]?(\d{2})(?:[ T].*)?$")
_SCALAR = (str, int, float, bool)


# ---------------------------------------------------------------- 색인용

def to_yyyymmdd(value: Any) -> int | None:
    """날짜를 int YYYYMMDD로 바꾼다. 값이 없으면 None.

    받는 형식: "2026-04-28", "20260428", 20260428, "2026-04-28 10:00:00", date/datetime.
    형식이 틀리면 ValueError.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"날짜 형식이 아닙니다: {value!r}")
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.year * 10000 + value.month * 100 + value.day
    if isinstance(value, int):
        s = str(value)
    elif isinstance(value, str):
        s = value.strip()
        if not s:
            return None
    else:
        raise ValueError(f"날짜 형식이 아닙니다: {value!r}")

    m = _DATE_RE.match(s)
    if not m:
        raise ValueError(f"날짜 형식이 아닙니다: {value!r}")
    y, mo, d = (int(g) for g in m.groups())
    try:
        _dt.date(y, mo, d)
    except ValueError as e:
        raise ValueError(f"없는 날짜입니다: {value!r}") from e
    return y * 10000 + mo * 100 + d


def prepare_leak_metadata(posted_at: Any, known_at: Any, business_group_id: Any) -> dict:
    """색인할 때 각 문서 metadata에 합칠 누출 방지 필드를 만든다.

    값이 없으면 지어내지 않는다. 날짜는 0, business_group_id는 ""로 채우고 누락 표시를 남긴다.
    """
    p = to_yyyymmdd(posted_at)
    k = to_yyyymmdd(known_at)
    g = "" if business_group_id is None else str(business_group_id).strip()
    return {
        "posted_at": p if p is not None else 0,
        "known_at": k if k is not None else 0,
        "business_group_id": g,
        "leak_fields_missing": p is None or k is None or g == "",
        "known_at_missing": k is None,
    }


# ---------------------------------------------------------------- 검색용

def _invalid(source: str, message: str) -> RetrievalError:
    return RetrievalError(source=source, reason="invalid_filter", message=message)


def _is_yyyymmdd_int(v: Any) -> bool:
    if not isinstance(v, int) or isinstance(v, bool):
        return False
    if not 10000101 <= v <= 99991231:
        return False
    try:
        _dt.date(v // 10000, v // 100 % 100, v % 100)
    except ValueError:
        return False
    return True


def validate_filters(filters: Any, source: str) -> None:
    """filters 공통 키를 확인한다. 어기면 RetrievalError(invalid_filter)."""
    if not isinstance(filters, dict):
        raise _invalid(source, f"filters는 dict여야 합니다: {type(filters).__name__}")
    mode = filters.get("mode")
    if mode not in MODES:
        raise _invalid(source, f"mode는 {MODES} 중 하나여야 합니다: {mode!r}")
    posted = filters.get("target_posted_at")
    if not _is_yyyymmdd_int(posted):
        raise _invalid(source, f"target_posted_at은 8자리 int(YYYYMMDD)여야 합니다: {posted!r}")
    gid = filters.get("target_business_group_id")
    if mode == "EVALUATION":
        if not isinstance(gid, str) or not gid.strip():
            raise _invalid(source, f"EVALUATION 모드에는 target_business_group_id(str)가 필요합니다: {gid!r}")
    elif gid is not None and not isinstance(gid, str):
        raise _invalid(source, f"target_business_group_id는 str여야 합니다: {gid!r}")


def _validate_extra(extra: Any, source: str) -> dict:
    if extra is None:
        return {}
    if not isinstance(extra, dict):
        raise _invalid(source, f"extra는 dict여야 합니다: {type(extra).__name__}")
    for key, value in extra.items():
        if not isinstance(key, str) or not key:
            raise _invalid(source, f"extra 키는 빈 문자열이 아닌 str여야 합니다: {key!r}")
        if key in LEAK_KEYS:
            raise _invalid(source, f"extra로 누출 방지 키를 바꿀 수 없습니다: {key}")
        if not isinstance(value, _SCALAR):
            raise _invalid(source, f"extra 값은 str/int/float/bool여야 합니다: {key}={value!r}")
    return extra


def _rules(filters: dict, extra: dict | None, source: str) -> list[tuple[str, str, Any]]:
    """규칙 정의 하나. (키, 연산자, 값) 목록. 연산자: $lt, $eq, $ne."""
    validate_filters(filters, source)
    extra = _validate_extra(extra, source)

    rules: list[tuple[str, str, Any]] = [("known_at", "$lt", filters["target_posted_at"])]
    if filters["mode"] == "EVALUATION":
        rules.append(("leak_fields_missing", "$eq", False))
        rules.append(("business_group_id", "$ne", filters["target_business_group_id"]))
    for key, value in extra.items():
        rules.append((key, "$eq", value))
    return rules


def build_where(filters: dict, extra: dict | None = None, *, source: str) -> dict:
    """Chroma where 조건. 조건이 2개 이상이면 $and로 묶는다.

    Chroma는 조건이 1개뿐인 $and를 받지 않으므로, 그때는 그 조건 하나만 돌려준다.
    """
    conds = [{key: {op: value}} for key, op, value in _rules(filters, extra, source)]
    if len(conds) == 1:
        return conds[0]
    return {"$and": conds}


_MISSING = object()


def _same_type(a: Any, b: Any) -> bool:
    # Chroma처럼 bool과 int를 구분한다.
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    return type(a) is type(b)


def _check(op: str, actual: Any, expected: Any) -> bool:
    if actual is _MISSING or not _same_type(actual, expected):
        return False
    if op == "$lt":
        return actual < expected
    if op == "$eq":
        return actual == expected
    if op == "$ne":
        return actual != expected
    raise AssertionError(op)


def build_predicate(
    filters: dict, extra: dict | None = None, *, source: str
) -> Callable[[dict], bool]:
    """BM25 후보 거르기용 조건. build_where와 같은 규칙.

    metadata에 키가 없거나 타입이 다르면 통과시키지 않는다.
    """
    rules = _rules(filters, extra, source)

    def predicate(metadata: dict) -> bool:
        return all(_check(op, metadata.get(key, _MISSING), value) for key, op, value in rules)

    return predicate


def date_unverified(metadata: dict) -> bool:
    """운영 모드 결과에 "날짜 미확인"을 표시할지. known_at을 모르는 자료면 True."""
    if "known_at_missing" in metadata:
        return bool(metadata["known_at_missing"])
    return not metadata.get("known_at")
