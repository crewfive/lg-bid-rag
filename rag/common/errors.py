"""검색 실패를 나타내는 공용 예외 RetrievalError.

검색 함수(retrieve)는 실패하면 이 예외를 raise한다. 빈 리스트는 "정상 검색, 0건"만 뜻한다.
검색 함수 안에서는 재시도하지 않고 retryable만 표시한다. 재시도는 그래프 노드가 1회 한다.
"""

from __future__ import annotations

SOURCES = ("R1", "R2", "R3")

# reason -> retryable
REASONS = {
    "timeout": True,
    "rate_limit": True,
    "server_error": True,
    "invalid_filter": False,
    "config_error": False,
    "unknown": False,
}

# 클래스 이름으로 분류한다 (openai·chromadb·httpx를 import하지 않기 위해).
_TIMEOUT_NAMES = {
    "APITimeoutError",
    "TimeoutError",
    "TimeoutException",
    "ReadTimeout",
    "ConnectTimeout",
    "WriteTimeout",
    "PoolTimeout",
}
_RATE_LIMIT_NAMES = {"RateLimitError"}
_SERVER_ERROR_NAMES = {
    "InternalServerError",
    "APIConnectionError",
    "ConnectionError",
    "ConnectionResetError",
    "ConnectionAbortedError",
    "ConnectionRefusedError",
    "BrokenPipeError",
    "ConnectError",
    "RemoteProtocolError",
    "RemoteDisconnected",
}
_CONFIG_ERROR_NAMES = {
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
    "InvalidCollectionException",
    "CollectionNotFoundError",
}


def _cause_to_str(cause: BaseException | None) -> str | None:
    if cause is None:
        return None
    return f"{type(cause).__name__}: {cause}"


class RetrievalError(Exception):
    """검색 실패.

    Args:
        source: "R1" / "R2" / "R3"
        reason: timeout, rate_limit, server_error, invalid_filter, config_error, unknown
        message: 사람이 읽는 설명
        cause: 원래 예외 (없으면 None)

    retryable은 reason으로 자동으로 정해진다.
    """

    def __init__(
        self,
        source: str,
        reason: str,
        message: str,
        cause: BaseException | None = None,
    ) -> None:
        if source not in SOURCES:
            raise ValueError(f"source는 {SOURCES} 중 하나여야 합니다: {source!r}")
        if reason not in REASONS:
            raise ValueError(f"reason은 {tuple(REASONS)} 중 하나여야 합니다: {reason!r}")
        self.source = source
        self.reason = reason
        self.message = message
        self.cause = cause
        super().__init__(f"[{source}/{reason}] {message}")
        if cause is not None:
            self.__cause__ = cause

    @property
    def retryable(self) -> bool:
        return REASONS[self.reason]

    def to_state(self) -> dict:
        """그래프 상태에 넣을 값. 직렬화할 수 있도록 cause는 문자열로 바꾼다."""
        return {
            "source": self.source,
            "reason": self.reason,
            "retryable": self.retryable,
            "message": self.message,
            "cause": _cause_to_str(self.cause),
        }

    @classmethod
    def from_exception(cls, e: BaseException, source: str) -> "RetrievalError":
        """openai·chroma 등에서 난 예외를 reason으로 분류해 RetrievalError로 감싼다."""
        if isinstance(e, RetrievalError):
            return e
        reason = classify(e)
        return cls(source=source, reason=reason, message=_cause_to_str(e) or "", cause=e)


def _mro_names(e: BaseException) -> set[str]:
    return {c.__name__ for c in type(e).__mro__}


def classify(e: BaseException) -> str:
    """예외를 reason 문자열로 분류한다."""
    names = _mro_names(e)
    text = str(e).lower()

    # APITimeoutError는 APIConnectionError의 하위 클래스라 timeout을 먼저 본다.
    if names & _TIMEOUT_NAMES:
        return "timeout"
    if names & _RATE_LIMIT_NAMES:
        return "rate_limit"
    if names & _CONFIG_ERROR_NAMES:
        return "config_error"
    if names & _SERVER_ERROR_NAMES:
        return "server_error"

    status = getattr(e, "status_code", None)
    if isinstance(status, int):
        if status == 429:
            return "rate_limit"
        if status >= 500:
            return "server_error"
        if status in (401, 403):
            return "config_error"

    # 컬렉션 없음 (chromadb 버전에 따라 ValueError 등으로 옴)
    if "collection" in text and ("does not exist" in text or "not found" in text):
        return "config_error"
    # API 키 없음 (openai.OpenAIError: The api_key client option must be set ...)
    if "OpenAIError" in names and "api_key" in text:
        return "config_error"
    # openai 미설치
    if "ImportError" in names:
        return "config_error"

    return "unknown"


def from_exception(e: BaseException, source: str) -> RetrievalError:
    """RetrievalError.from_exception과 같다."""
    return RetrievalError.from_exception(e, source)
