"""Model tokenizer and lossless R3 query splitting."""

from __future__ import annotations

from threading import Lock

from rag.common import EMBEDDING_MODEL

MAX_EMBEDDING_TOKENS = 8191
_LOCK = Lock()
_ENCODING = None


def embedding_encoding():
    """Load the embedding model's encoding through the official tiktoken API."""
    global _ENCODING
    with _LOCK:
        if _ENCODING is not None:
            return _ENCODING
        import tiktoken

        encoding = tiktoken.encoding_for_model(EMBEDDING_MODEL)
        if encoding.name != "cl100k_base":
            raise ValueError(f"Unexpected embedding tokenizer: {encoding.name}")
        _ENCODING = encoding
        return encoding


def split_query(pages: list[str], encoding, limit: int = MAX_EMBEDDING_TOKENS) -> list[tuple[str, int]]:
    """Keep a short query intact; split an oversized query at page boundaries first.

    A page exceeding the limit is divided at Unicode character boundaries. The
    returned strings concatenate to exactly the original newline-joined query.
    """
    query = "\n".join(pages)
    count = lambda value: len(encoding.encode_ordinary(value))
    if count(query) <= limit:
        return [(query, count(query))]

    parts: list[str] = []
    current = ""
    for index, page in enumerate(pages):
        segment = ("\n" if index else "") + page
        if current and count(current + segment) <= limit:
            current += segment
            continue
        if current:
            parts.append(current)
            current = ""
        while segment and count(segment) > limit:
            low, high = 1, len(segment)
            while low < high:
                mid = (low + high + 1) // 2
                if count(segment[:mid]) <= limit:
                    low = mid
                else:
                    high = mid - 1
            if count(segment[:low]) > limit:
                raise ValueError("A single character exceeds the embedding token limit")
            parts.append(segment[:low])
            segment = segment[low:]
        current = segment
    if current:
        parts.append(current)
    assert "".join(parts) == query
    return [(part, count(part)) for part in parts]
