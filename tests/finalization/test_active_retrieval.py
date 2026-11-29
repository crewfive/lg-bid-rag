import copy
import json
from types import SimpleNamespace
from pathlib import Path
import pytest
from rag.retrieval_config import load_active, default_manifest, sha256
from rag.evaluation_tools import provenance


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


@pytest.fixture
def active(tmp_path, monkeypatch):
    import rag.retrieval_config as cfg
    monkeypatch.setattr(cfg, 'data_path', lambda p: tmp_path / p)
    entries = {}
    for source in ['R2', 'R3']:
        mf = tmp_path / 'processed' / (source + '.json')
        docs = tmp_path / 'processed' / (source + '_docs.json')
        write(mf, {'collection_name': source.lower() + '_new'})
        write(docs, [])
        entries[source] = {'method': 'vector' if source == 'R2' else 'hybrid', 'top_k': 5, 'pool_size': 20,
                           'manifest': mf.relative_to(tmp_path).as_posix(), 'manifest_sha256': sha256(mf),
                           'documents': docs.relative_to(tmp_path).as_posix(), 'documents_sha256': sha256(docs),
                           'evaluation': 'processed/eval'}
    conf = {'schema_version': 1, 'sources': entries}
    write(tmp_path / 'processed/r2_r3_active.json', conf)
    return tmp_path, conf


def test_default_resolves_activated_index(active):
    root, _ = active
    assert default_manifest('R2') == root / 'processed/R2.json'
    assert default_manifest('R3') == root / 'processed/R3.json'


def test_no_activation_retains_legacy_compatibility(tmp_path, monkeypatch):
    import rag.retrieval_config as cfg
    monkeypatch.setattr(cfg, 'data_path', lambda p: tmp_path / p)
    assert default_manifest('R2') == tmp_path / 'processed/r2_smoke_index_manifest.json'
    with pytest.raises(FileNotFoundError):
        load_active()


def test_changed_manifest_never_silently_falls_back(active):
    root, _ = active
    write(root / 'processed/R2.json', {'tampered': True})
    with pytest.raises(ValueError):
        default_manifest('R2')


def test_unsafe_relative_path_rejected(active):
    root, conf = active
    conf['sources']['R2']['manifest'] = '../outside.json'
    write(root / 'processed/r2_r3_active.json', conf)
    with pytest.raises(ValueError):
        load_active()


def test_corrupt_active_configuration_rejected(active):
    root, _ = active
    (root / 'processed/r2_r3_active.json').write_text('{broken', encoding='utf-8')
    with pytest.raises(ValueError):
        default_manifest('R3')


def test_verified_ordinal_file_fallback_does_not_certify_text():
    meta = {'bid_ord': '000', 'bid_ord_basis': 'catalog binding', 'ordinal_source_file': 'notice/file.hwp',
            'ordinal_source_sha256': 'file-hash', 'ordinal_catalog_sha256': 'catalog-hash', 'evidence_location': 'section 3'}
    before = copy.deepcopy(meta)
    p = provenance(meta)
    assert p['file'] == 'notice/file.hwp'
    assert p['evidence_verified'] is False
    assert meta == before
    meta['evidence_file'] = 'explicit.hwp'
    assert provenance(meta)['file'] == 'explicit.hwp'


def test_unsubstantiated_ordinal_path_is_not_used():
    assert provenance({'ordinal_source_file': 'guess.hwp'})['file'] == ''


@pytest.fixture
def indexed(tmp_path, monkeypatch):
    import chromadb
    from rag.common import EMBEDDING_MODEL, prepare_leak_metadata
    import rag.retrieval_config as cfg
    import rag.r3 as r3
    monkeypatch.setenv('RAG_CHROMA_PATH', str(tmp_path / 'chroma'))
    monkeypatch.setenv('RAG_DATA_ROOT', str(tmp_path))
    monkeypatch.setattr(cfg, 'data_path', lambda p: tmp_path / p)
    monkeypatch.setattr(r3, 'tokenize', lambda t: t.split())
    client_calls = []
    def client():
        client_calls.append(True)
        return SimpleNamespace(embeddings=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(
            data=[SimpleNamespace(embedding=[1.0, 0.0])], usage=SimpleNamespace(total_tokens=1))))
    monkeypatch.setattr(r3, 'make_embedding_client', client)
    db = chromadb.PersistentClient(path=str(tmp_path / 'chroma'))
    sources = {}
    for source in ['R2', 'R3']:
        meta = prepare_leak_metadata(20250101, 20250101, 'OTHER')
        meta.update(source=source, bid_no='PAST', bid_ord='000', bid_ord_basis='catalog',
                    ordinal_source_file='notice.hwp', ordinal_source_sha256='source', ordinal_catalog_sha256='catalog',
                    evidence_location='section 1', title='signal')
        docs = [{'id': source + ':1', 'text': 'signal', 'metadata': meta}]
        dp = tmp_path / 'processed' / (source + '_docs.json')
        mp = tmp_path / 'processed' / (source + '_manifest.json')
        write(dp, docs)
        col = db.create_collection(source.lower() + '_new', embedding_function=None)
        col.add(ids=[docs[0]['id']], documents=['signal'], metadatas=[meta], embeddings=[[1.0, 0.0]])
        write(mp, {'collection_name': col.name, 'document_count': 1, 'embedding_model': EMBEDDING_MODEL,
                   'chroma_path': str(tmp_path / 'chroma'), 'input_sha256': sha256(dp)})
        sources[source] = {'method': 'vector' if source == 'R2' else 'hybrid', 'top_k': 5, 'pool_size': 20,
                           'documents': dp.relative_to(tmp_path).as_posix(), 'documents_sha256': sha256(dp),
                           'manifest': mp.relative_to(tmp_path).as_posix(), 'manifest_sha256': sha256(mp),
                           'evaluation': 'processed/eval'}
    write(tmp_path / 'processed/r2_r3_active.json', {'schema_version': 1, 'sources': sources})
    return db, client_calls


@pytest.mark.parametrize('source,method', [('R2', 'vector'), ('R3', 'hybrid')])
def test_real_collection_default_dispatch_and_nonmutating_display(indexed, source, method):
    from rag.r2 import retrieve as r2
    from rag.r3 import retrieve as r3
    trace = {}
    result = (r2 if source == 'R2' else r3)('signal', {'mode': 'EVALUATION', 'target_posted_at': 20260101,
                                                    'target_business_group_id': 'TARGET'}, trace=trace)
    assert len(result) == 1 and result[0]['metadata']['retrieval_method'] == method
    assert result[0]['metadata']['source_file'] == 'notice.hwp'
    assert result[0]['metadata'].get('evidence_verified') is not True
    assert trace['collection_name'] == source.lower() + '_new'
    stored = indexed[0].get_collection(source.lower() + '_new').get(include=['metadatas'])
    assert 'source_file' not in stored['metadatas'][0]


def test_empty_candidates_return_without_api(indexed):
    from rag.r3 import retrieve
    assert retrieve('signal', {'mode': 'EVALUATION', 'target_posted_at': 20240101,
                               'target_business_group_id': 'TARGET'}) == []
    assert indexed[1] == []


def test_invalid_filter_is_not_empty_success(indexed):
    from rag.r2 import retrieve
    from rag.common import RetrievalError
    with pytest.raises(RetrievalError) as caught:
        retrieve('signal', {'mode': 'EVALUATION', 'target_posted_at': 20260101})
    assert caught.value.to_state()['retryable'] is False
    assert caught.value.to_state()['reason'] == 'invalid_filter'
