"""Portable pointers to locally verified indexes. Never index evaluation gold."""
import hashlib
import json
from pathlib import Path
from rag.paths import data_path

METHODS = {"R2": "vector", "R3": "hybrid"}
CONFIG_NAME = "r2_r3_active.json"


def load_json(path):
    return Path(path).read_text(encoding="utf-8-sig")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def root_path():
    return data_path("processed").resolve().parent


def within_root(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("활성 설정 경로가 RAGData 밖을 가리킵니다.")
    return path


def load_active(root=None, required=True):
    root = Path(root).resolve() if root is not None else root_path()
    path = root / "processed" / CONFIG_NAME
    if not path.is_file():
        if required:
            raise FileNotFoundError("먼저 activate_r2_r3.py로 새 색인을 연결하세요: " + str(path))
        return None
    config = json.loads(load_json(path))
    if config.get("schema_version") != 1:
        raise ValueError("지원하지 않는 활성 설정 버전")
    for source, method in METHODS.items():
        entry = config["sources"][source]
        if entry["method"] != method or entry["top_k"] != 5 or entry["pool_size"] != 20:
            raise ValueError("활성 설정과 제출 검색 방식 불일치: " + source)
        for key in ("manifest", "documents"):
            file = within_root(root, entry[key])
            if not file.is_file() or sha256(file) != entry[key + "_sha256"]:
                raise ValueError("활성 설정 이후 파일 변경/누락: " + source + " " + key)
        within_root(root, entry["evaluation"])
    return config


def default_manifest(source):
    if source not in METHODS:
        raise ValueError("source는 R2 또는 R3이어야 합니다.")
    config = load_active(required=False)
    if config is not None:
        return within_root(root_path(), config["sources"][source]["manifest"])
    # Backward compatibility before explicit activation; corrupted active config never falls back.
    return data_path("processed/" + ("r2_smoke_index_manifest.json" if source == "R2" else "r3_index_manifest.json"))
