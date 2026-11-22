import datetime as dt

import pytest

from rag.common import (
    RetrievalError,
    build_predicate,
    build_where,
    date_unverified,
    prepare_leak_metadata,
    to_yyyymmdd,
    validate_filters,
)

TARGET = 20260428
EVAL = {"mode": "EVALUATION", "target_posted_at": TARGET, "target_business_group_id": "G1"}
OPER = {"mode": "OPERATION", "target_posted_at": TARGET}


# ---------------------------------------------------------------- 날짜 변환

@pytest.mark.parametrize(
    "value",
    ["2026-04-28", "20260428", 20260428, "2026.04.28", "2026-04-28 10:00:00", dt.date(2026, 4, 28)],
)
def test_date_conversion(value):
    assert to_yyyymmdd(value) == 20260428


@pytest.mark.parametrize("value", [None, "", "  "])
def test_date_missing(value):
    assert to_yyyymmdd(value) is None


@pytest.mark.parametrize("value", ["2026-13-01", "2026-02-30", "abc", 2026428, True, 3.5])
def test_date_invalid(value):
    with pytest.raises(ValueError):
        to_yyyymmdd(value)


def test_prepare_full():
    m = prepare_leak_metadata("2026-04-01", "20260410", "G7")
    assert m == {
        "posted_at": 20260401,
        "known_at": 20260410,
        "business_group_id": "G7",
        "leak_fields_missing": False,
        "known_at_missing": False,
    }
    assert all(isinstance(m[k], int) for k in ("posted_at", "known_at"))


def test_prepare_missing():
    m = prepare_leak_metadata(None, "", None)
    assert m == {
        "posted_at": 0,
        "known_at": 0,
        "business_group_id": "",
        "leak_fields_missing": True,
        "known_at_missing": True,
    }
    m2 = prepare_leak_metadata(None, 20260101, "G1")
    assert m2["leak_fields_missing"] is True and m2["known_at_missing"] is False


# ---------------------------------------------------------------- validate_filters

@pytest.mark.parametrize(
    "filters",
    [
        None,
        {},
        {"mode": "evaluation", "target_posted_at": TARGET, "target_business_group_id": "G1"},
        {"mode": "EVALUATION", "target_posted_at": "20260428", "target_business_group_id": "G1"},
        {"mode": "EVALUATION", "target_posted_at": 2026042, "target_business_group_id": "G1"},
        {"mode": "EVALUATION", "target_posted_at": 20261340, "target_business_group_id": "G1"},
        {"mode": "EVALUATION", "target_posted_at": True, "target_business_group_id": "G1"},
        {"mode": "EVALUATION", "target_posted_at": TARGET},
        {"mode": "EVALUATION", "target_posted_at": TARGET, "target_business_group_id": ""},
        {"mode": "EVALUATION", "target_posted_at": TARGET, "target_business_group_id": 1},
        {"mode": "OPERATION", "target_posted_at": TARGET, "target_business_group_id": 1},
    ],
)
def test_validate_filters_invalid(filters):
    with pytest.raises(RetrievalError) as ei:
        validate_filters(filters, "R2")
    assert ei.value.reason == "invalid_filter"
    assert ei.value.retryable is False
    assert ei.value.source == "R2"


def test_validate_filters_ok():
    validate_filters(EVAL, "R1")
    validate_filters(OPER, "R1")
    validate_filters({**OPER, "target_business_group_id": "G1"}, "R1")


def test_bad_extra():
    with pytest.raises(RetrievalError) as ei:
        build_where(OPER, {"known_at": 1}, source="R1")
    assert ei.value.reason == "invalid_filter"
    with pytest.raises(RetrievalError):
        build_predicate(OPER, {"tags": ["a"]}, source="R1")


# ---------------------------------------------------------------- build_where 형태

def test_where_evaluation():
    assert build_where(EVAL, source="R1") == {
        "$and": [
            {"known_at": {"$lt": TARGET}},
            {"leak_fields_missing": {"$eq": False}},
            {"business_group_id": {"$ne": "G1"}},
        ]
    }


def test_where_operation_single_condition_no_and():
    # Chroma는 조건 1개짜리 $and를 받지 않는다.
    assert build_where(OPER, source="R1") == {"known_at": {"$lt": TARGET}}


def test_where_extra():
    w = build_where(OPER, {"bid_no": "B1", "bid_ord": "000"}, source="R1")
    assert w == {
        "$and": [
            {"known_at": {"$lt": TARGET}},
            {"bid_no": {"$eq": "B1"}},
            {"bid_ord": {"$eq": "000"}},
        ]
    }


# ---------------------------------------------------------------- where와 predicate가 같은 결과인지

def _doc(i, posted, known, gid, **extra):
    return {"id": f"d{i}", **prepare_leak_metadata(posted, known, gid), **extra}


DOCS = [
    _doc(0, 20260101, 20260105, "G1", bid_no="B1", bid_ord="000"),  # 같은 사업, 과거
    _doc(1, 20260101, 20260105, "G2", bid_no="B1", bid_ord="000"),  # 다른 사업, 과거
    _doc(2, 20260428, 20260428, "G2", bid_no="B1", bid_ord="000"),  # 같은 날 (known_at == 대상일)
    _doc(3, 20260301, 20260501, "G2", bid_no="B1", bid_ord="001"),  # 결과가 나중에 알려짐
    _doc(4, None, None, "G2", bid_no="B2", bid_ord="000"),  # 날짜 없음
    _doc(5, 20260101, 20260105, None, bid_no="B1", bid_ord="000"),  # 사업 id 없음
    _doc(6, 20260101, None, "G3", bid_no="B1", bid_ord="000"),  # known_at 없음
    _doc(7, 20250101, 20250201, "G1", bid_no="B1", bid_ord="000"),  # 같은 사업 작년 결과
]


def _eval_where(where, meta):
    """Chroma where 문법을 해석하는 작은 참조 구현 (테스트용)."""
    if "$and" in where:
        return all(_eval_where(w, meta) for w in where["$and"])
    ((key, cond),) = where.items()
    ((op, val),) = cond.items()
    if key not in meta:
        return False
    a = meta[key]
    if isinstance(a, bool) != isinstance(val, bool):
        return False
    return {"$lt": a < val if not isinstance(a, str) else False, "$eq": a == val, "$ne": a != val}[op]


def _ids_where(filters, extra=None):
    w = build_where(filters, extra, source="R1")
    return {d["id"] for d in DOCS if _eval_where(w, d)}


def _ids_pred(filters, extra=None):
    p = build_predicate(filters, extra, source="R1")
    return {d["id"] for d in DOCS if p(d)}


@pytest.mark.parametrize(
    "filters, extra",
    [
        (EVAL, None),
        (OPER, None),
        (EVAL, {"bid_no": "B1", "bid_ord": "000"}),
        (OPER, {"bid_no": "B1", "bid_ord": "000"}),
        ({**EVAL, "target_business_group_id": "G2"}, None),
        ({**OPER, "target_posted_at": 20260601}, None),
    ],
)
def test_where_and_predicate_agree(filters, extra):
    assert _ids_where(filters, extra) == _ids_pred(filters, extra)


def test_expected_sets():
    assert _ids_pred(EVAL) == {"d1"}
    assert _ids_pred(OPER) == {"d0", "d1", "d4", "d5", "d6", "d7"}
    assert _ids_pred(OPER, {"bid_no": "B1", "bid_ord": "000"}) == {"d0", "d1", "d5", "d6", "d7"}


def test_missing_fields_dropped_in_evaluation_kept_in_operation():
    missing = {d["id"] for d in DOCS if d["leak_fields_missing"]}
    assert missing == {"d4", "d5", "d6"}
    assert not (_ids_pred(EVAL) & missing)
    assert not (_ids_where(EVAL) & missing)
    assert missing <= _ids_pred(OPER)
    assert missing <= _ids_where(OPER)


def test_same_business_only_dropped_in_evaluation():
    assert "d7" not in _ids_pred(EVAL)
    assert "d7" in _ids_pred(OPER)


def test_predicate_missing_key_or_wrong_type_rejected():
    p = build_predicate(OPER, source="R1")
    assert p({}) is False
    assert p({"known_at": "20260101"}) is False
    assert p({"known_at": 20260101}) is True


def test_date_unverified():
    by_id = {d["id"]: d for d in DOCS}
    assert date_unverified(by_id["d4"]) is True
    assert date_unverified(by_id["d6"]) is True
    assert date_unverified(by_id["d1"]) is False
    assert date_unverified(by_id["d5"]) is False  # known_at은 있음
    assert date_unverified({"known_at": 0}) is True
    assert date_unverified({"known_at": 20260101}) is False
