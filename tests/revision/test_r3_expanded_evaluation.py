"""Independent boundary checks for graded retrieval evaluation."""
import importlib.util
from pathlib import Path
import pytest

SPEC=importlib.util.spec_from_file_location('r3_expanded_eval',Path(__file__).resolve().parents[2]/'scripts'/'retrieval'/'evaluate_r3_expanded.py')
e=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(e)

def docs(n):
    return {str(i):{'id':f'd{i}','metadata':{'bid_no':str(i),'bid_ord':'000'}} for i in range(n)}

def hits(ds,ids): return [ds[str(i)] for i in ids]

def test_recall_and_capped_recall_are_distinct():
    d=docs(10);s=e.score_query(hits(d,range(5)),{b:2 for b in d},d)['metrics']['strict']
    assert s['recall_at_5']==.5 and s['capped_recall_at_5']==1 and s['precision_at_5']==1

def test_zero_relevance_stays_in_precision_not_recall():
    d=docs(2)
    a=e.score_query(hits(d,[0]),{'0':1,'1':0},d)
    b=e.score_query(hits(d,[0]),{'0':0,'1':0},d)
    r=e.aggregate([{'query_id':'a','status':'success','scored':a},{'query_id':'b','status':'success','scored':b}],2)
    m=r['metrics']['related'];assert m['recall_query_count']==1 and m['precision_query_count']==2
    assert m['macro_recall_at_5']==1 and m['macro_precision_at_5']==.25
    assert r['metrics']['strict']['macro_recall_at_5'] is None

def test_two_candidates_precision_uses_two():
    d=docs(2);s=e.score_query(hits(d,[0,1]),{'0':1,'1':1},d)['metrics']['related']
    assert s['precision_at_5']==1 and s['precision_fixed5']==.4

def test_short_return_does_not_inflate_precision():
    d=docs(8);s=e.score_query(hits(d,[0]),{b:1 for b in d},d)['metrics']['related']
    assert s['precision_at_5']==.2

def test_normal_empty_results_score_zero():
    d=docs(2);s=e.score_query([],{'0':2,'1':0},d)['metrics']['strict']
    assert s['recall_at_5']==0 and s['precision_at_5']==0

def test_no_candidates_is_defined():
    s=e.score_query([],{},{} )['metrics']['related']
    assert s['recall_at_5'] is None and s['precision_at_5']==0

def test_error_does_not_become_zero_result():
    s=e.aggregate([{'query_id':'a','status':'error'}],1)
    assert s['status']=='incomplete' and s['metrics'] is None

@pytest.mark.parametrize('value',[None,True,'2',3,-1,1.5])
def test_invalid_grade(value):
    with pytest.raises(ValueError):e.grade(value)

@pytest.mark.parametrize('bad',['duplicate','unjudged','wrong_id','wrong_ordinal'])
def test_invalid_hits(bad):
    d=docs(2);h=[dict(d['0'],metadata=dict(d['0']['metadata']))];labels={'0':2}
    if bad=='duplicate':h*=2
    if bad=='unjudged':h=[d['1']]
    if bad=='wrong_id':h[0]['id']='incorrect'
    if bad=='wrong_ordinal':h[0]['metadata']['bid_ord']='001'
    with pytest.raises(ValueError):e.score_query(h,labels,d)

def test_unreturned_relevant_changes_recall_not_precision():
    d=docs(10);h=hits(d,range(5))
    a=e.score_query(h,{b:(2 if int(b)<5 else 0) for b in d},d)['metrics']['strict']
    b=e.score_query(h,{b:2 for b in d},d)['metrics']['strict']
    assert a['precision_at_5']==b['precision_at_5'] and a['recall_at_5']!=b['recall_at_5']

@pytest.mark.parametrize('mutation',['query','filter','duplicate','missing'])
def test_saved_results_contract(mutation):
    q={'query_id':'q','query_text':'old','target_posted_at':'20260101','target_business_group_id':'A'}
    r={'method':'hybrid','query_id':'q','query':'old','filters':e.query_filters(q),'status':'success','results':[]}
    rs=[r]
    if mutation=='query':r['query']='new'
    if mutation=='filter':r['filters']['target_business_group_id']='B'
    if mutation=='duplicate':rs*=2
    if mutation=='missing':rs=[]
    with pytest.raises(ValueError):e.validate_saved(rs,[q],['hybrid'])

def test_related_and_strict_are_separate():
    d=docs(3);s=e.score_query(hits(d,[0,1,2]),{'0':2,'1':1,'2':0},d)
    assert s['metrics']['related']['hits']==2 and s['metrics']['strict']['hits']==1
