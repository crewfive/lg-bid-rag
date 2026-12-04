"""Check actual R3 default calls against the selected evaluation. API calls occur."""
import argparse
import csv
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--data-root',type=Path,required=True)
    a=ap.parse_args();root=a.data_root.resolve();os.environ['RAG_DATA_ROOT']=str(root)
    os.environ.setdefault('RAG_CHROMA_PATH',str(root/'chroma'))
    from rag.retrieval_config import load_active,within_root,sha256
    from rag.r3 import retrieve
    from rag.common import RetrievalError
    conf=load_active(root);entry=conf['sources']['R3']
    if entry['method']!='hybrid_weighted':raise ValueError('가중 hybrid를 먼저 활성 설정에 적용하세요.')
    proof=entry['selection_evaluation'];run=within_root(root,proof['directory'])
    if sha256(run/'summary.json')!=proof['summary_sha256']:raise ValueError('선택 평가 summary 변경')
    summary=json.loads((run/'summary.json').read_text(encoding='utf-8-sig'))
    for name,digest in summary['hashes'].items():
        fs=list((run/'inputs').glob(name+'.*'))
        if len(fs)!=1 or sha256(fs[0])!=digest:raise ValueError('평가 입력 변경: '+name)
    with (run/'inputs/queries.csv').open(encoding='utf-8-sig',newline='') as f:queries=list(csv.DictReader(f))
    records=json.loads((run/'inputs/details.json').read_text(encoding='utf-8-sig'))
    expected={x['query_id']:x for x in records if x['method']=='hybrid_weighted'}
    if len(queries)!=15 or set(expected)!={q['query_id'] for q in queries}:raise ValueError('질문 범위 불일치')
    out=root/'processed'/('r3_default_check_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));out.mkdir()
    results=[]
    for q in queries:
        trace={};rec={'query_id':q['query_id']}
        filters={'mode':'EVALUATION','target_posted_at':int(q['target_posted_at']),'target_business_group_id':q['target_business_group_id']}
        try:
            # Intentionally omit method, weights and manifest: exercise actual defaults.
            hits=retrieve(q['query_text'],filters,trace=trace)
            previous=expected[q['query_id']]['results'][:5]
            old_ids=[h['id'] for h in previous];new_ids=[h['id'] for h in hits]
            profile_ok=(trace.get('selected_method')=='hybrid_weighted' and trace.get('vector_weight')==1 and trace.get('bm25_weight')==2 and trace.get('collection_name')==entry['collection'])
            rec.update(status='success',profile_ok=profile_ok,top5_identical=old_ids==new_ids,
                       membership_identical=set(old_ids)==set(new_ids),expected_ids=old_ids,actual_ids=new_ids,
                       results=hits,trace=trace)
        except RetrievalError as e:rec.update(status='error',error=e.to_state())
        results.append(rec)
        (out/'details.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
        if rec['status']=='error':break
    ok=len(results)==15 and all(x.get('profile_ok') and x.get('top5_identical') for x in results)
    report={'passed':ok,'completed_queries':len(results),'expected_queries':15,'method':'hybrid_weighted','vector_weight':1,'bm25_weight':2,'evaluation':proof,'note':'Top5 차이가 있으면 details의 전후 ID를 확인. 자동으로 점수 또는 원인 해결을 주장하지 않음.'}
    (out/'status.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('기본 호출 검사:',ok,'저장:',out)
    return 0 if ok else 2
if __name__=='__main__':raise SystemExit(main())
