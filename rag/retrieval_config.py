"""Portable pointers to locally verified indexes. Never index evaluation gold."""
import hashlib
import json
from pathlib import Path
from rag.paths import data_path

# Legacy activation/finalization contract; new R3 selection uses active settings.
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
            raise FileNotFoundError("먼저 python -m scripts.retrieval.activate_r2_r3로 새 색인을 연결하세요: " + str(path))
        return None
    config = json.loads(load_json(path))
    if config.get("schema_version") != 1:
        raise ValueError("지원하지 않는 활성 설정 버전")
    for source, method in METHODS.items():
        entry = config["sources"][source]
        allowed = {method, "hybrid_weighted"}
        if entry["method"] not in allowed or entry["top_k"] != 5 or entry["pool_size"] != 20:
            raise ValueError("활성 설정과 제출 검색 방식 불일치: " + source)
        if source in METHODS:
            expected_weights = (1.0, 2.0) if entry["method"] == "hybrid_weighted" else (1.0, 1.0)
            defaults = (None, None) if entry["method"] == "hybrid_weighted" else (1.0, 1.0)
            actual_weights = (entry.get("vector_weight", defaults[0]), entry.get("bm25_weight", defaults[1]))
            if any(type(x) not in (int, float) for x in actual_weights) or actual_weights != expected_weights:
                raise ValueError(source + " 활성 가중치 불일치")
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


def load_active_documents(source):
    """Read the hash-checked active corpus, without opening Chroma or calling an API."""
    import re
    from rag.common import prepare_leak_metadata
    if source not in METHODS:
        raise ValueError("source must be R2 or R3")
    root = root_path()
    entry = load_active(root)["sources"][source]
    raw = within_root(root, entry["documents"]).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != entry["documents_sha256"]:
        raise ValueError("Active documents changed during reading")
    documents = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(documents, list):
        raise ValueError("Documents must be a list")
    seen_ids, seen_notices = set(), set()
    for doc in documents:
        identifier, text, meta = doc["id"], doc["text"], doc["metadata"]
        if not isinstance(identifier, str) or not identifier or identifier in seen_ids:
            raise ValueError("Missing or duplicate document id")
        if not isinstance(text, str) or not text.strip() or meta.get("source") != source:
            raise ValueError("Invalid document text/source")
        bid, order = meta.get("bid_no"), meta.get("bid_ord")
        if not isinstance(bid, str) or not bid.strip() or not isinstance(order, str) or not re.fullmatch(r"[0-9]{3}", order):
            raise ValueError("A verified bid_no and three-character bid_ord are required")
        expected = prepare_leak_metadata(meta.get("posted_at") or None,
                                         meta.get("known_at") or None,
                                         meta.get("business_group_id"))
        if any(type(meta.get(k)) is not type(v) or meta.get(k) != v for k, v in expected.items()):
            raise ValueError("Inconsistent leakage metadata: " + identifier)
        key = (bid, order)
        if source == "R2" and key in seen_notices:
            raise ValueError("Duplicate R2 notice/ordinal")
        seen_ids.add(identifier)
        seen_notices.add(key)
    return documents, digest


def document_source(doc):
    """Preserve source locations without promoting them to verified quotations."""
    m = doc["metadata"]
    return {
        "file": m.get("evidence_file") or m.get("source_file") or m.get("ordinal_source_file") or None,
        "location": m.get("evidence_location") or None,
        "workbook": m.get("source_workbook") or None,
        "sheet": m.get("source_sheet") or None,
        "row": m.get("source_row"),
        "sha256": m.get("source_sha256") or m.get("ordinal_source_sha256") or None,
    }


def load_reference_records(path, source, documents_digest):
    """Reference files are separate from indexed text and bound to one corpus version."""
    raw = Path(path).read_bytes()
    store = json.loads(raw.decode("utf-8-sig"))
    if store.get("schema_version") != 1 or store.get("source") != source:
        raise ValueError("Invalid reference schema/source")
    if store.get("documents_sha256") != documents_digest:
        raise ValueError("Reference file belongs to a different document version")
    if not isinstance(store.get("records"), list):
        raise ValueError("Reference records must be a list")
    records = {}
    for record in store["records"]:
        identifier = record.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in records:
            raise ValueError("Missing or duplicate reference id")
        if record.get("review_status") not in {"pending", "approved"}:
            raise ValueError("review_status must be pending or approved")
        records[identifier] = record
    return records, hashlib.sha256(raw).hexdigest()


def reference_status(record, doc, filters):
    """Check reference availability independently of the source document date."""
    from rag.common import build_predicate, prepare_leak_metadata, to_yyyymmdd
    if record is None:
        return "missing"
    meta = doc["metadata"]
    if record.get("bid_no") != meta["bid_no"] or record.get("bid_ord") != meta["bid_ord"]:
        raise ValueError("Reference notice/ordinal does not match the retrieved document")
    if record["review_status"] != "approved":
        return "unreviewed"
    for key in ("review_note", "known_at_basis"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError("Approved reference needs " + key)
    known = to_yyyymmdd(record.get("known_at"))
    if known is None:
        return "date_unverified"
    if known < meta["known_at"]:
        raise ValueError("Reference availability precedes source document availability")
    reference_meta = prepare_leak_metadata(meta["posted_at"] or None, known,
                                           meta["business_group_id"])
    if not build_predicate(filters, source=meta["source"])(reference_meta):
        return "excluded_by_time"
    return "ready"


def resolve_selected_documents(items, documents, filters, source):
    """Resolve ids against the trusted corpus and recheck the execution filter."""
    from rag.common import build_predicate, RetrievalError
    if not isinstance(items, list):
        raise RetrievalError(source, "invalid_filter", "Input must be a list of ids or result dictionaries")
    by_id = {d["id"]: d for d in documents}
    keep = build_predicate(filters, source=source)
    result, seen = [], set()
    for item in items:
        identifier = item if isinstance(item, str) else item.get("id") if isinstance(item, dict) else None
        if not isinstance(identifier, str) or identifier not in by_id:
            raise RetrievalError(source, "invalid_filter", "Selected id is absent from the active corpus")
        doc = by_id[identifier]
        if not keep(doc["metadata"]):
            raise RetrievalError(source, "invalid_filter", "Selected id violates the execution filter")
        if isinstance(item, dict):
            supplied = item.get("metadata", {})
            if not isinstance(supplied, dict) or any(
                k in supplied and supplied[k] != doc["metadata"][k]
                for k in ("bid_no", "bid_ord")
            ):
                raise RetrievalError(source, "invalid_filter", "Result metadata does not match its id")
        if identifier not in seen:
            result.append(doc)
            seen.add(identifier)
    return result


def optional_text(value, name):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(name + " must be text or null")
    return value.strip() or None


def text_list(value, name):
    if value is None:
        return None
    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError(name + " must be a list of nonempty strings or null")
    return list(dict.fromkeys(v.strip() for v in value))


def source_location(value):
    """Allowlist provenance fields; do not forward arbitrary evaluation annotations."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("source must be an object or null")
    out = {k: optional_text(value.get(k), k)
           for k in ("file", "sheet", "location", "sha256")}
    row = value.get("row")
    if row is not None and (type(row) is not int or row < 1):
        raise ValueError("source.row must be a positive integer or null")
    out["row"] = row
    return out


def has_source_location(value):
    return bool(value and value.get("file") and (
        value.get("location") or (value.get("sheet") and value.get("row"))))


from contextlib import contextmanager


@contextmanager
def integration_errors(source):
    from rag.common import RetrievalError
    try:
        yield
    except RetrievalError:
        raise
    except Exception as exc:
        raise RetrievalError(source, "config_error",
                             "Reference data or active configuration is invalid", exc) from exc


def r3_search_defaults():
    """Honor active selection; no activation uses the selected 1:2 default."""
    config = load_active(required=False)
    if config is None:
        return "hybrid_weighted", 1.0, 2.0
    entry = config["sources"]["R3"]
    if entry["method"] == "hybrid_weighted":
        return "hybrid_weighted", entry["vector_weight"], entry["bm25_weight"]
    return "hybrid", 1.0, 1.0


def r2_search_defaults():
    """Respect legacy active vector until explicitly selected; otherwise weighted 1:2."""
    config = load_active(required=False)
    if config is None:
        return "hybrid_weighted", 1.0, 2.0
    entry = config["sources"]["R2"]
    if entry["method"] == "hybrid_weighted":
        return "hybrid_weighted", entry["vector_weight"], entry["bm25_weight"]
    return "vector", 1.0, 1.0
