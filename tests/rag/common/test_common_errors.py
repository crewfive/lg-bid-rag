import json

import pytest

from rag.common import REASONS, RetrievalError, from_exception


@pytest.mark.parametrize(
    "reason, retryable",
    [
        ("timeout", True),
        ("rate_limit", True),
        ("server_error", True),
        ("invalid_filter", False),
        ("config_error", False),
        ("unknown", False),
    ],
)
def test_retryable_follows_reason(reason, retryable):
    err = RetrievalError(source="R1", reason=reason, message="x")
    assert err.retryable is retryable


def test_six_reasons():
    assert set(REASONS) == {"timeout", "rate_limit", "server_error", "invalid_filter", "config_error", "unknown"}


def test_bad_source_or_reason():
    with pytest.raises(ValueError):
        RetrievalError(source="R4", reason="timeout", message="x")
    with pytest.raises(ValueError):
        RetrievalError(source="R1", reason="nope", message="x")


def test_to_state_cause_string_and_serializable():
    cause = ValueError("bad thing")
    err = RetrievalError(source="R2", reason="unknown", message="실패", cause=cause)
    state = err.to_state()
    assert state == {
        "source": "R2",
        "reason": "unknown",
        "retryable": False,
        "message": "실패",
        "cause": "ValueError: bad thing",
    }
    json.dumps(state)  # 직렬화 가능


def test_to_state_without_cause():
    assert RetrievalError(source="R3", reason="timeout", message="m").to_state()["cause"] is None


# --- 가짜 openai·chroma 예외 (클래스 이름만 같게) ---

def _make(name, base=Exception, **attrs):
    cls = type(name, (base,), {})
    e = cls(attrs.pop("msg", name))
    for k, v in attrs.items():
        setattr(e, k, v)
    return e


OpenAIError = type("OpenAIError", (Exception,), {})
APIError = type("APIError", (OpenAIError,), {})
APIConnectionError = type("APIConnectionError", (APIError,), {})
APITimeoutError = type("APITimeoutError", (APIConnectionError,), {})


@pytest.mark.parametrize(
    "exc, reason",
    [
        (APITimeoutError("timed out"), "timeout"),  # APIConnectionError의 하위지만 timeout
        (TimeoutError("t"), "timeout"),
        (_make("RateLimitError", APIError, status_code=429), "rate_limit"),
        (_make("InternalServerError", APIError, status_code=500), "server_error"),
        (APIConnectionError("conn"), "server_error"),
        (ConnectionResetError("reset"), "server_error"),
        (_make("RemoteProtocolError"), "server_error"),
        (_make("AuthenticationError", APIError, status_code=401), "config_error"),
        (_make("NotFoundError", msg="Collection r2 does not exist"), "config_error"),
        (ValueError("Collection r1_chunks does not exist."), "config_error"),
        (OpenAIError("The api_key client option must be set"), "config_error"),
        (_make("APIStatusError", APIError, status_code=503), "server_error"),
        (KeyError("x"), "unknown"),
        (RuntimeError("?"), "unknown"),
    ],
)
def test_from_exception_classification(exc, reason):
    err = from_exception(exc, "R1")
    assert err.reason == reason
    assert err.source == "R1"
    assert err.cause is exc
    assert err.retryable is REASONS[reason]
    assert err.to_state()["cause"] == f"{type(exc).__name__}: {exc}"


def test_from_exception_keeps_retrieval_error():
    original = RetrievalError(source="R2", reason="invalid_filter", message="m")
    assert from_exception(original, "R2") is original
