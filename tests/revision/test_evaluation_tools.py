import pytest
from rag.common import rrf,prepare_leak_metadata
from rag.evaluation_tools import weighted_rrf,diagnose,provenance,rank_of,legacy_title_candidates

F={'mode':'EVALUATION','target_posted_at':20260101,'target_business_group_id':'TARGET'}
def doc(bid='A',known=20250101,group='OTHER',order='000'):
    return {'id':bid,'text':'근거','metadata':dict(prepare_leak_metadata(20250101,known,group),bid_no=bid,bid_ord=order,title='GPU 구축',agency='기관')}
L={'link_id':'L1','candidate_bid_no':'A','candidate_bid_ord':'000'}

def test_equal_weights_preserve_ties_and_rrf():
    rankings=[['z','a','b'],['b','a','z']]
    assert weighted_rrf(rankings)==rrf(rankings)

def test_invalid_weights():
    for weights in [(0,1),(float('nan'),1),(-1,1),(1,)]:
        with pytest.raises(ValueError):weighted_rrf([[],[]],weights)

def test_missing_and_filters_and_depth_are_separate():
    assert diagnose(L,[],F,[])['reason']=='입력 문서 없음'
    assert diagnose(L,[doc(known=20260101)],F,[])['reason']=='필터 제외'
    assert diagnose(L,[doc(group='TARGET')],F,[])['reason']=='필터 제외'
    assert diagnose(L,[doc()],F,[])['reason']=='필터 통과·반환 범위 밖'
    assert diagnose(L,[doc()],F,[],indexed_ids=set())['reason']=='색인 문서 없음'

def test_rank_and_ordinals():
    result=[doc(str(i)) for i in range(5)]+[doc(order='001')]
    d=diagnose(L,[doc()],F,result)
    assert d['rank']==6 and d['ordinal_rank'] is None and d['reason']=='후순위 회수'

def test_path_is_not_verified_ordinal():
    p=provenance({'evidence_file':'000/test.hwp'})
    assert p['bid_ord']=='미확인' and p['bid_ord_status']=='검토 필요'

def test_legacy_title_applies_date_and_group():
    docs=[doc('ok'),doc('future',known=20260101),doc('self',group='TARGET')]
    assert [d['id'] for d in legacy_title_candidates(docs,F,'GPU 사업','기관','target')]==['ok']
