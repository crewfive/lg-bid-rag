import pytest

from app.services import result_store


@pytest.fixture(autouse=True)
def temp_store(tmp_path, monkeypatch):
    """결과 저장소를 테스트마다 임시 SQLite로 바꾼다."""
    monkeypatch.setattr(result_store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(result_store, "DB_PATH", tmp_path / "test.db")
    result_store.init_result_store()
