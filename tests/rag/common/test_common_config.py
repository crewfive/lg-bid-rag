import builtins
import os
import sys
from pathlib import Path

import pytest

from rag.common import EMBEDDING_MODEL, RRF_K, RetrievalError, chroma_path, rrf
from rag.common import config


def test_constants():
    assert EMBEDDING_MODEL == "text-embedding-3-small"
    assert RRF_K == 60


def test_chroma_path_from_env(monkeypatch, tmp_path):
    target = Path("C:/rag_data/chroma") if os.name == "nt" else Path("/tmp/rag_data/chroma")
    monkeypatch.setenv("RAG_CHROMA_PATH", str(target))
    p = chroma_path("R1")
    assert p == target.absolute()
    assert not p.exists()  # 폴더를 만들지 않음


def test_chroma_path_korean_env_is_config_error(monkeypatch):
    monkeypatch.setenv("RAG_CHROMA_PATH", "C:/Users/지능형자동화실습/chroma")
    with pytest.raises(RetrievalError) as ei:
        chroma_path("R2")
    err = ei.value
    assert err.reason == "config_error"
    assert err.retryable is False
    assert err.source == "R2"
    assert "RAG_CHROMA_PATH 에 영문 경로를 지정하세요" in err.message


def test_chroma_path_relative_inside_korean_cwd(monkeypatch, tmp_path):
    korean = tmp_path / "한글폴더"
    korean.mkdir()
    monkeypatch.chdir(korean)
    monkeypatch.setenv("RAG_CHROMA_PATH", "chroma")
    with pytest.raises(RetrievalError) as ei:
        chroma_path("R1")
    assert ei.value.reason == "config_error"


def test_chroma_path_default_windows(monkeypatch):
    monkeypatch.delenv("RAG_CHROMA_PATH", raising=False)
    monkeypatch.setattr(config, "_is_windows", lambda: True)
    monkeypatch.setenv("LOCALAPPDATA", "C:/Users/abc/AppData/Local")
    p = chroma_path("R1")
    assert p.parts[-3:] == ("Local", "lg-bid-rag", "chroma")
    assert "abc" in str(p)


def test_chroma_path_default_windows_korean_user(monkeypatch):
    monkeypatch.delenv("RAG_CHROMA_PATH", raising=False)
    monkeypatch.setattr(config, "_is_windows", lambda: True)
    monkeypatch.setenv("LOCALAPPDATA", "C:/Users/홍길동/AppData/Local")
    with pytest.raises(RetrievalError) as ei:
        chroma_path("R3")
    assert ei.value.reason == "config_error"


def test_chroma_path_default_posix(monkeypatch):
    monkeypatch.delenv("RAG_CHROMA_PATH", raising=False)
    monkeypatch.setattr(config, "_is_windows", lambda: False)
    monkeypatch.setattr(config.Path, "home", classmethod(lambda cls: Path("/home/abc")))
    p = chroma_path("R1")
    assert p.parts[-2:] == (".lg-bid-rag", "chroma")


def test_make_embedding_client_uses_max_retries_0(monkeypatch):
    calls = {}

    class FakeOpenAI:
        def __init__(self, **kwargs):
            calls.update(kwargs)

    fake_module = type(sys)("openai")
    fake_module.OpenAI = FakeOpenAI
    monkeypatch.setitem(sys.modules, "openai", fake_module)
    client = config.make_embedding_client()
    assert isinstance(client, FakeOpenAI)
    assert calls == {"max_retries": 0}  # api_key를 코드에서 넘기지 않음


def test_module_import_without_openai(monkeypatch):
    # openai가 없어도 rag.common import는 된다 (함수 안에서만 import)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "openai":
            raise ModuleNotFoundError("No module named 'openai'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "openai", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    import importlib

    import rag.common.config as cfg

    importlib.reload(cfg)
    with pytest.raises(ModuleNotFoundError) as ei:
        cfg.make_embedding_client()
    from rag.common import from_exception

    assert from_exception(ei.value, "R1").reason == "config_error"


def test_rrf():
    vec = ["a", "b", "c"]
    bm25 = ["b", "d", "a"]
    out = rrf([vec, bm25])
    scores = dict(out)
    assert scores["a"] == pytest.approx(1 / 61 + 1 / 63)
    assert scores["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert scores["c"] == pytest.approx(1 / 63)
    assert scores["d"] == pytest.approx(1 / 62)
    assert [i for i, _ in out] == ["b", "a", "d", "c"]


def test_rrf_custom_k_and_empty():
    assert rrf([]) == []
    assert rrf([["x"]], k=0) == [("x", 1.0)]
    # 한 목록 안 중복은 처음 순위만
    assert dict(rrf([["x", "x"]]))["x"] == pytest.approx(1 / 61)
