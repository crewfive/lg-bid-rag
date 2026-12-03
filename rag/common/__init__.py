"""R1·R2·R3가 함께 쓰는 공용 RAG 모듈."""

from .config import (
    CHROMA_PATH_ENV,
    EMBEDDING_MODEL,
    RRF_K,
    chroma_client,
    chroma_path,
    make_embedding_client,
    rrf,
)
from .errors import REASONS, SOURCES, RetrievalError, from_exception
from .filetype import detect_format
from .leakage import (
    MODES,
    build_predicate,
    build_where,
    date_unverified,
    prepare_leak_metadata,
    to_yyyymmdd,
    validate_filters,
)

__all__ = [
    "CHROMA_PATH_ENV",
    "EMBEDDING_MODEL",
    "MODES",
    "REASONS",
    "RRF_K",
    "SOURCES",
    "RetrievalError",
    "build_predicate",
    "build_where",
    "chroma_client",
    "chroma_path",
    "date_unverified",
    "detect_format",
    "from_exception",
    "make_embedding_client",
    "prepare_leak_metadata",
    "rrf",
    "to_yyyymmdd",
    "validate_filters",
]
