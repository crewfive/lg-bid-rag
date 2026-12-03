"""공통 설정값과 도우미 (임베딩 모델, RRF, Chroma 저장 위치)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Hashable, Iterable, Sequence

from .errors import RetrievalError

EMBEDDING_MODEL = "text-embedding-3-small"
RRF_K = 60

CHROMA_PATH_ENV = "RAG_CHROMA_PATH"


def _is_windows() -> bool:
    return os.name == "nt"


def _default_chroma_path() -> Path:
    if _is_windows():
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        return root / "lg-bid-rag" / "chroma"
    return Path.home() / ".lg-bid-rag" / "chroma"


_CLIENTS: dict[str, object] = {}


def chroma_client(path: Path):
    """같은 경로의 Chroma 클라이언트를 하나만 만들어 재사용한다.

    chromadb는 같은 경로의 첫 초기화가 여러 스레드에서 겹치면 실패한다("Could not connect to tenant" 등).
    서버는 요청을 받기 전에 한 번 연다(app/main.py lifespan). 서버 밖에서 여러 스레드로 쓸 때도 먼저 한 번 부른다.
    """
    key = str(Path(path).absolute())
    if key not in _CLIENTS:
        import chromadb

        _CLIENTS[key] = chromadb.PersistentClient(path=key)
    return _CLIENTS[key]


def chroma_path(source: str) -> Path:
    """Chroma 저장 위치.

    환경변수 RAG_CHROMA_PATH, 없으면 Windows는 %LOCALAPPDATA%\\lg-bid-rag\\chroma,
    그 밖에는 ~/.lg-bid-rag/chroma. 폴더는 만들지 않는다.
    경로에 ASCII가 아닌 글자가 있으면 RetrievalError(config_error).
    (Windows에서 hnswlib가 한글 경로에 색인 파일을 제대로 쓰지 못한다.)
    """
    env = os.environ.get(CHROMA_PATH_ENV, "").strip()
    path = Path(env).expanduser() if env else _default_chroma_path()
    path = path.absolute()
    if not str(path).isascii():
        raise RetrievalError(
            source=source,
            reason="config_error",
            message=(
                f"Chroma 저장 경로에 영문이 아닌 글자가 있습니다: {path}. "
                f"RAG_CHROMA_PATH 에 영문 경로를 지정하세요."
            ),
        )
    return path


def make_embedding_client():
    """검색용 OpenAI 클라이언트. SDK 자체 재시도를 끈다(max_retries=0).

    API 키는 환경변수(OPENAI_API_KEY)에서만 읽는다.
    openai가 없거나 키가 없으면 예외가 난다. 검색 함수에서 from_exception으로 감싸면 config_error가 된다.
    """
    import openai  # 설치되지 않아도 이 모듈은 import되도록 함수 안에서 import한다.

    return openai.OpenAI(max_retries=0)


def rrf(
    rank_lists: Iterable[Sequence[Hashable]], k: int = RRF_K
) -> list[tuple[Hashable, float]]:
    """순위 목록 여러 개를 Reciprocal Rank Fusion으로 합친다.

    각 목록은 관련도가 높은 순서의 id 목록이다. 점수 = Σ 1 / (k + 순위), 순위는 1부터.
    한 목록 안에서 같은 id가 다시 나오면 처음 순위만 쓴다.
    점수 내림차순으로 (id, score)를 돌려준다. 동점이면 먼저 나온 id가 앞선다.
    """
    scores: dict[Hashable, float] = {}
    for ranked in rank_lists:
        seen: set = set()
        for rank, doc_id in enumerate(ranked, start=1):
            if doc_id in seen:
                continue
            seen.add(doc_id)
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)
