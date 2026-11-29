import json
from types import SimpleNamespace
import pytest
import chromadb
from rag.common import prepare_leak_metadata,RetrievalError
from rag import r3,r2

@pytest.fixture
def index(tmp_path,monkeypatch):
    monkeypatch.setenv('RAG_CHROMA_PATH',str(tmp_path/'chroma'))
    monkeypatch.setattr(r3,'tokenize',lambda text:text.lower().split())
    db=chromadb.PersistentClient(path=str(tmp_path/'chroma'))
    c=db.create_collection('test_revision',embedding_function=None)
    meta=[dict(prepare_leak_metadata(20250101,20250101,'BG1'),bid_no='A',title='GPU'),dict(prepare_leak_metadata(20250101,20250101,'BG2'),bid_no='B',title='software')]
    c.add(ids=['A','B'],documents=['gpu cloud','software rule'],metadatas=meta,embeddings=[[1.,0.],[0.,1.]])
    path=tmp_path/'manifest.json';path.write_text(json.dumps({'embedding_model':r3.EMBEDDING_MODEL,'chroma_path':str(tmp_path/'chroma'),'collection_name':'test_revision','document_count':2}))
    monkeypatch.setattr(r3,'make_embedding_client',lambda:SimpleNamespace(embeddings=SimpleNamespace(create=lambda **kw:SimpleNamespace(data=[SimpleNamespace(embedding=[1.,0.])],usage=SimpleNamespace(total_tokens=3)))))
    return path

F={'mode':'EVALUATION','target_posted_at':20260101,'target_business_group_id':'TARGET'}

def test_weighted_default_same_and_trace(index):
    a=r3.retrieve('gpu',F,top_k=2,manifest_path=index)
    trace={};b=r3.retrieve('gpu',F,top_k=2,method='hybrid_weighted',manifest_path=index,trace=trace)
    assert [(x['id'],x['score']) for x in a]==[(x['id'],x['score']) for x in b]
    assert trace['embedding_tokens']==3 and set(trace['candidate_ids'])=={'A','B'}

def test_no_api_for_empty_or_bm25(index,monkeypatch):
    def fail():raise AssertionError('unexpected API')
    monkeypatch.setattr(r3,'make_embedding_client',fail)
    assert r3.retrieve('gpu',dict(F,target_posted_at=19000101),manifest_path=index)==[]
    assert r2.retrieve('gpu',F,method='bm25',manifest_path=index)[0]['id']=='A'

def test_r2_error_source(index):
    with pytest.raises(RetrievalError) as e:r2.retrieve('gpu',{'mode':'EVALUATION','target_posted_at':20260101},manifest_path=index)
    assert e.value.to_state()['source']=='R2'
