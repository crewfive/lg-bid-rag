import json
from pathlib import Path
from types import SimpleNamespace
import sys
import pytest
from rag import r2, r3, retrieval_config as cfg
from rag.common import prepare_leak_metadata
from scripts.retrieval.select_r2_default import validate_evaluation, update_config

F = dict(mode='EVALUATION',target_posted_at=20260101,target_business_group_id='TARGET')

@pytest.fixture
def active(tmp_path,monkeypatch):
    monkeypatch.setenv('RAG_DATA_ROOT',str(tmp_path));monkeypatch.setenv('RAG_CHROMA_PATH',str(tmp_path/'chroma'))
    p=tmp_path/'processed';p.mkdir()
    entries={}
    for source,method in [('R2','vector'),('R3','hybrid_weighted')]:
        docs=p/(source+'_docs.json');docs.write_text('[]');manifest=p/(source+'_manifest.json');manifest.write_text('{}')
        entries[source]=dict(method=method,top_k=5,pool_size=20,manifest=manifest.relative_to(tmp_path).as_posix(),manifest_sha256=cfg.sha256(manifest),documents=docs.relative_to(tmp_path).as_posix(),documents_sha256=cfg.sha256(docs),evaluation='processed/eval')
        if source=='R3':entries[source].update(vector_weight=1.0,bm25_weight=2.0)
    conf=dict(schema_version=1,sources=entries);path=p/cfg.CONFIG_NAME
    def write():path.write_text(json.dumps(conf),encoding='utf-8')
    write();return tmp_path,conf,write,path

def test_legacy_and_new_defaults(active):
    root,c,w,p=active
    assert cfg.r2_search_defaults()==('vector',1.0,1.0)
    c['sources']['R2'].update(method='hybrid_weighted',vector_weight=1,bm25_weight=2);w()
    assert cfg.r2_search_defaults()==cfg.r3_search_defaults()==('hybrid_weighted',1,2)
    p.unlink();assert cfg.r2_search_defaults()==('hybrid_weighted',1,2)

@pytest.mark.parametrize('weights',[(1,1),(True,2),('1',2),(1,None)])
def test_invalid_weights(active,weights):
    root,c,w,p=active;c['sources']['R2'].update(method='hybrid_weighted',vector_weight=weights[0],bm25_weight=weights[1]);w()
    with pytest.raises(ValueError):cfg.load_active(root)

def test_r2_wrapper_and_candidate_defaults(monkeypatch):
    calls=[]
    def fake(*args,**kwargs):calls.append(kwargs);return []
    monkeypatch.setattr(r3,'retrieve',fake)
    monkeypatch.setattr(r2,'search_same_agency',lambda *a,**k:[])
    monkeypatch.setattr(r2,'merge_candidate_pools',lambda *a,**k:[])
    r2.retrieve('q',F);r2.retrieve_candidates('q',F,agency='A');r2.retrieve('q',F,method='vector');r2.retrieve('q',F,method='hybrid_weighted',vector_weight=2,bm25_weight=1)
    assert [(c['method'],c['vector_weight'],c['bm25_weight']) for c in calls]==[(None,None,None),(None,None,None),('vector',None,None),('hybrid_weighted',2,1)]

@pytest.mark.parametrize('method,weights,expected',[(None,(None,None),('hybrid_weighted',1,2)),('hybrid_weighted',(None,None),('hybrid_weighted',1,2)),('hybrid',(None,None),('hybrid',1,1)),('vector',(None,None),('vector',1,1)),('hybrid_weighted',(2,1),('hybrid_weighted',2,1))])
def test_shared_dispatch_without_external_api(active,monkeypatch,method,weights,expected):
    root,c,w,p=active;c['sources']['R2'].update(method='hybrid_weighted',vector_weight=1,bm25_weight=2)
    mf=root/'processed/R2_manifest.json';mf.write_text(json.dumps(dict(embedding_model=r3.EMBEDDING_MODEL,chroma_path=str(root/'chroma'),collection_name='test_empty',document_count=0)))
    c['sources']['R2']['manifest_sha256']=cfg.sha256(mf);w()
    col=SimpleNamespace(count=lambda:0,get=lambda **kw:dict(ids=[],documents=[],metadatas=[]))
    monkeypatch.setitem(sys.modules,'chromadb',SimpleNamespace(PersistentClient=lambda **kw:SimpleNamespace(get_collection=lambda **kw:col)))
    trace={};assert r2.retrieve('q',F,method=method,vector_weight=weights[0],bm25_weight=weights[1],trace=trace)==[]
    assert (trace['selected_method'],trace['vector_weight'],trace['bm25_weight'])==expected


def test_activation_preserves_r3(active):
    root,c,w,p=active;run=root/'processed/eval';run.mkdir()
    for name in ('summary.json','documents_snapshot.json','rescore.json','reference.json','manifest.json'):(run/name).write_text('{}')
    new=update_config(c,root,run,run/'manifest.json',run/'documents_snapshot.json',run/'rescore.json',run/'reference.json',{'collection':'new'})
    assert new['sources']['R3']==c['sources']['R3'];assert c['sources']['R2']['method']=='vector';assert new['sources']['R2']['method']=='hybrid_weighted'
