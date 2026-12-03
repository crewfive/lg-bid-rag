"""같은 경로의 Chroma 클라이언트는 하나만 만들어 재사용한다(동시 첫 초기화 실패 방지)."""

from concurrent.futures import ThreadPoolExecutor

from rag.common import chroma_client


def test_same_path_reuses_one_client_and_threads_share_it(tmp_path):
    first = chroma_client(tmp_path / "chroma")  # 서버 lifespan처럼 먼저 한 번 연다
    with ThreadPoolExecutor(8) as ex:
        clients = list(ex.map(lambda _: chroma_client(tmp_path / "chroma"), range(16)))
    assert all(c is first for c in clients)
    assert chroma_client(tmp_path / "other") is not first
