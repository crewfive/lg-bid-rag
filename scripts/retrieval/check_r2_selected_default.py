"""Live check of 7 default R2 calls against the saved 1:2 rankings; no activation."""
import argparse,csv,json,os,math
from pathlib import Path
from datetime import datetime
from rag.retrieval_config import load_active,within_root,r2_search_defaults
from rag.r2 import retrieve,retrieve_candidates,get_suitability_references
from rag.final_checks import check_results


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data-root',type=Path,required=True);a=p.parse_args();root=a.data_root.resolve()
    os.environ['RAG_DATA_ROOT']=str(root);os.environ.setdefault('RAG_CHROMA_PATH',str(root/'chroma'))
    entry=load_active(root)['sources']['R2']
    if r2_search_defaults()!=('hybrid_weighted',1.0,2.0):raise ValueError('R2 기본 설정 미적용')
    run=within_root(root,entry['evaluation']);details=json.loads((run/'details.json').read_text(encoding='utf-8-sig'))
    with (run/'queries_snapshot.csv').open(encoding='utf-8-sig',newline='') as f:qs=list(csv.DictReader(f))
    expected={r['query_id']:r for r in details if r['method']=='hybrid_weighted'}
    if len(qs)!=7 or len(expected)!=7:raise ValueError('확장 평가 기록 불일치')
    checks=[]
    for q in qs:
        trace={};qid=q['query_id'];f=expected[qid]['filters'];got=retrieve(q['query_text'],f,trace=trace)
        check_results(got,f,'R2');want=expected[qid]['results'][:5]
        ok=([x['id'] for x in got]==[x['id'] for x in want] and all(math.isclose(x['score'],y['score'],rel_tol=1e-9,abs_tol=1e-12) for x,y in zip(got,want)))
        checks.append({'query_id':qid,'matches_saved_top5':ok,'selected_method':trace['selected_method'],'vector_weight':trace['vector_weight'],'bm25_weight':trace['bm25_weight'],'collection':trace['collection_name'],'ids':[x['id'] for x in got]})
    # Check the graph entrypoint independently; agency supplementation changes the list.
    q=qs[0];f=expected[q['query_id']]['filters'];trace={}
    candidates=retrieve_candidates(q['query_text'],f,agency=q['target_agency'],top_k=20,agency_limit=5,pool_size=20,trace=trace)
    check_results(candidates,f,'R2');ids=[x['id'] for x in candidates]
    refs=get_suitability_references(ids[:5],f,reference_path=within_root(root,entry['reference_file']),allowed_candidate_ids=ids)
    graph_ok=(trace['selected_method'],trace['vector_weight'],trace['bm25_weight'])==('hybrid_weighted',1.0,2.0) and len(ids)==len(set(ids)) and len(ids)<=25
    ok=graph_ok and all(x['matches_saved_top5'] and (x['selected_method'],x['vector_weight'],x['bm25_weight'])==('hybrid_weighted',1.0,2.0) and x['collection']==entry['collection'] for x in checks)
    report={'status':'pass' if ok else 'review_required','checks':checks,'graph_candidate_call':{'pass':graph_ok,'count':len(ids),'reference_status':[{'id':r['id'],'status':r['reference_status']} for r in refs]},'note':'Agent/LangGraph end-to-end not tested; missing/date_unverified references are not errors.'}
    path=root/'processed'/('r2_default_check_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.json');path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(report['status'],path)
    if not ok:raise SystemExit(1)
if __name__=='__main__':main()
