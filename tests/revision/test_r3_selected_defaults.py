import copy
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from rag import r3,r2
from rag import retrieval_config as cfg
from select_r3_default import updated_config


def test_no_config_selects_weighted(monkeypatch):
    monkeypatch.setattr(cfg,'load_active',lambda **kw:None)
    assert cfg.r3_search_defaults()==('hybrid_weighted',1.,2.)

@pytest.mark.parametrize('method,bm',[('hybrid',1.),('hybrid_weighted',2.)])
def test_active_selection_and_rollback(monkeypatch,method,bm):
    monkeypatch.setattr(cfg,'load_active',lambda **kw:{'sources':{'R3':{'method':method,'vector_weight':1.,'bm25_weight':bm}}})
    assert cfg.r3_search_defaults()==(method,1.,bm)


def test_config_update_preserves_r2_and_corpus():
    c={'sources':{'R2':{'method':'vector','anything':[1]},'R3':{'method':'hybrid','documents':'x','manifest':'y','evaluation':'old'}}}
    original=copy.deepcopy(c);new=updated_config(c,'hybrid_weighted',{'directory':'review'})
    assert c==original and new['sources']['R2']==original['sources']['R2']
    assert new['sources']['R3']['documents']=='x' and new['sources']['R3']['evaluation']=='old'
    assert updated_config(new,'hybrid')['sources']['R3']['bm25_weight']==1


def test_agent_wrapper_does_not_pin_old_method(monkeypatch):
    got={}
    def fake(*a,**kw):got.update(kw);return []
    monkeypatch.setattr(r3,'retrieve',fake)
    assert r3.retrieve_for_agent('q',{},reference_path='unused')==[]
    assert got['method'] is None and got['bm25_weight'] is None


def test_r2_keeps_explicit_vector_and_weights(monkeypatch):
    got={}
    def fake(*a,**kw):got.update(kw);return []
    monkeypatch.setattr(r3,'retrieve',fake)
    r2.retrieve('q',{})
    assert got['method']=='vector' and got['vector_weight']==got['bm25_weight']==1

@pytest.mark.parametrize('weights',[(None,None),(1,1),(True,2),(1,3)])
def test_weighted_config_rejects_bad_weights(tmp_path,weights):
    p=tmp_path/'processed';p.mkdir()
    for name in ['mf','docs']:(p/name).write_text('{}')
    ent={'method':'hybrid_weighted','top_k':5,'pool_size':20,'manifest':'processed/mf','documents':'processed/docs','manifest_sha256':cfg.sha256(p/'mf'),'documents_sha256':cfg.sha256(p/'docs'),'evaluation':'processed/old'}
    ent.update(vector_weight=weights[0],bm25_weight=weights[1])
    c={'schema_version':1,'sources':{'R2':dict(ent,method='vector'),'R3':ent}}
    (p/cfg.CONFIG_NAME).write_text(json.dumps(c))
    with pytest.raises(ValueError,match='가중치'):cfg.load_active(tmp_path)


def test_actual_default_uses_unequal_rrf_weights(tmp_path,monkeypatch):
    import chromadb
    from rag.common import prepare_leak_metadata
    monkeypatch.setenv('RAG_CHROMA_PATH',str(tmp_path/'db'))
    monkeypatch.setattr(r3,'r3_search_defaults',lambda:('hybrid_weighted',1.,2.))
    monkeypatch.setattr(r3,'tokenize',lambda x:x.split())
    db=chromadb.PersistentClient(path=str(tmp_path/'db'));c=db.create_collection('weighted_default_test',embedding_function=None)
    c.add(ids=['a','b','c'],documents=['other','target','third'],metadatas=[dict(prepare_leak_metadata(20250101,20250101,'BG'),bid_no=x,title=x) for x in ['a','b','c']],embeddings=[[1.,0.],[0.,1.],[-1.,0.]])
    p=tmp_path/'manifest.json';p.write_text(json.dumps({'embedding_model':r3.EMBEDDING_MODEL,'collection_name':c.name,'document_count':3,'chroma_path':str(tmp_path/'db')}))
    monkeypatch.setattr(r3,'make_embedding_client',lambda:SimpleNamespace(embeddings=SimpleNamespace(create=lambda **kw:SimpleNamespace(data=[SimpleNamespace(embedding=[1.,0.])],usage=SimpleNamespace(total_tokens=1)))))
    f={'mode':'EVALUATION','target_posted_at':20260101,'target_business_group_id':'TARGET'}
    trace={};default=r3.retrieve('target',f,manifest_path=p,trace=trace)
    explicit=r3.retrieve('target',f,method='hybrid_weighted',vector_weight=1,bm25_weight=2,manifest_path=p)
    old=r3.retrieve('target',f,method='hybrid',manifest_path=p)
    assert [(x['id'],x['score']) for x in default]==[(x['id'],x['score']) for x in explicit]
    assert [x['score'] for x in default]!=[x['score'] for x in old]
    assert trace['selected_method']=='hybrid_weighted' and trace['bm25_weight']==2
    assert all(x['metadata']['retrieval_bm25_weight']==2 for x in default)
