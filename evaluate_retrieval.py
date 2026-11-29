"""R2/R3 repeatable development evaluation. Never replaces old runs."""
import argparse,csv,hashlib,json,time
from pathlib import Path
from datetime import datetime
from rag.paths import data_path
from rag.common import RetrievalError
from rag.evaluation_tools import rank_of,diagnose,legacy_title_candidates

def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--source',choices=['R2','R3'],required=True)
    ap.add_argument('--queries',type=Path,required=True);ap.add_argument('--gold',type=Path,required=True)
    ap.add_argument('--documents',type=Path,required=True);ap.add_argument('--manifest',type=Path,required=True)
    ap.add_argument('--methods',nargs='+',choices=['vector','bm25','hybrid','hybrid_weighted','legacy_title','title_overlap'],default=['vector','bm25','hybrid'])
    ap.add_argument('--vector-weight',type=float,default=1);ap.add_argument('--bm25-weight',type=float,default=1)
    args=ap.parse_args()
    from rag.r2 import retrieve as r2
    from rag.r3 import retrieve as r3
    retrieve=r2 if args.source=='R2' else r3
    with args.queries.open(encoding='utf-8-sig',newline='') as f:queries=list(csv.DictReader(f))
    if 'legacy_title' in args.methods and (args.source!='R2' or any(not q.get('target_agency','').strip() for q in queries)):
        raise ValueError('legacy_title에는 R2 질문표 target_agency가 필요합니다.')
    goldrows=load(args.gold);gold={x['query_id']:x for x in goldrows};docs=load(args.documents)
    if not queries or len(gold)!=len(goldrows) or len(set(q['query_id'] for q in queries))!=len(queries) or set(gold)!=set(q['query_id'] for q in queries):raise ValueError('질문/정답 ID 불일치 또는 중복')
    for q in queries:
        if q['query_status']!='확정' or not q['query_text'].strip() or not q.get('query_source_file','').strip():raise ValueError('질문·원문 출처·확정상태 확인 필요: '+q['query_id'])
        if not gold[q['query_id']]['links']:raise ValueError('빈 정답 연결')
    import chromadb
    from rag.common import chroma_path
    manifest=load(args.manifest)
    if not (chroma_path(args.source)/'chroma.sqlite3').is_file():raise ValueError('Chroma DB가 없습니다.')
    collection=chromadb.PersistentClient(path=str(chroma_path(args.source))).get_collection(manifest['collection_name'],embedding_function=None)
    stored=collection.get(include=['documents','metadatas'])
    indexed={i:(t,m) for i,t,m in zip(stored['ids'],stored['documents'],stored['metadatas'])}
    expected={d['id']:(d['text'],d['metadata']) for d in docs}
    if indexed!=expected:raise ValueError('평가 JSON과 색인 본문/metadata 불일치. 새 manifest로 색인 후 실행하세요.')
    # Refuse a misleading full R2 evaluation if gold candidates are absent.
    bids={d['metadata']['bid_no'] for d in docs}
    missing=sorted({l['candidate_bid_no'] for g in goldrows for l in g['links']}-bids)
    if missing:raise ValueError('후보 원문 요약 추가 필요: '+', '.join(missing))
    out=data_path('processed')/(args.source.lower()+'_eval_v2_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));out.mkdir()
    hashes={}
    for label,p in [('queries',args.queries),('gold',args.gold),('documents',args.documents),('manifest',args.manifest)]:
        raw=p.read_bytes();hashes[label]=hashlib.sha256(raw).hexdigest();(out/(label+'_snapshot'+p.suffix)).write_bytes(raw)
    details=[];diagnostics=[];summary={};total=sum(len(g['links']) for g in goldrows)
    for method in args.methods:
        recalls=[];hits=0;strict=0;errors=0;seconds=[];tokens=0
        for q in queries:
            filters={'mode':'EVALUATION','target_posted_at':int(q['target_posted_at']),'target_business_group_id':q['target_business_group_id']}
            trace={};start=time.perf_counter();links=gold[q['query_id']]['links']
            rec={'method':method,'query_id':q['query_id'],'query':q['query_text'],'filters':filters,'gold_links':links}
            try:
                # top20 diagnostic, same pool20. Scoring uses only first5 documents.
                if method == 'legacy_title':
                    if args.source != 'R2' or not q.get('target_agency','').strip():
                        raise ValueError('legacy_title에는 R2 target_agency 원문 정보가 필요합니다.')
                    results=legacy_title_candidates(docs,filters,q['target_title'],q['target_agency'],q['target_bid_no'])
                    trace={'indexed_ids':[d['id'] for d in docs],'embedding_tokens':0,'source':'JSON baseline'}
                else:
                    results=retrieve(q['query_text'],filters,top_k=20,method=method,pool_size=20,manifest_path=args.manifest,vector_weight=args.vector_weight,bm25_weight=args.bm25_weight,trace=trace)
                h=sum(rank_of(results[:5],l['candidate_bid_no']) is not None for l in links)
                sh=sum(rank_of(results[:5],l['candidate_bid_no'],l['candidate_bid_ord']) is not None for l in links)
                hits+=h;strict+=sh;recalls.append(h/len(links));tokens+=trace.get('embedding_tokens',0)
                rec.update(status='success',results=results,hit_links=h,ordinal_hits=sh,trace=trace)
                for link in links:
                    d=diagnose(link,docs,filters,results,args.source,set(trace['indexed_ids']));d.update(query_id=q['query_id'],method=method);diagnostics.append(d)
            except RetrievalError as e:
                errors+=1;rec.update(status='error',error=e.to_state())
            rec['elapsed_seconds']=time.perf_counter()-start;seconds.append(rec['elapsed_seconds']);details.append(rec)
            (out/'details.json').write_text(json.dumps(details,ensure_ascii=False,indent=2),encoding='utf-8')
            print(method,q['query_id'],rec['status'],rec.get('hit_links','-'))
        summary[method]={'errors':errors,'matched_links':hits,'total_links':total,'micro_recall_at_5':None if errors else hits/total,'macro_recall_at_5':None if errors else sum(recalls)/len(queries),'ordinal_value_hits':strict,'elapsed_seconds':sum(seconds),'embedding_tokens':tokens}
    result={'evaluation_type':'개발용 평가; 최종 Agent 판정 미평가','hashes':hashes,'pool_size':20,'top_k':5,'vector_weight':args.vector_weight,'bm25_weight':args.bm25_weight,'methods':summary}
    for name,obj in [('summary.json',result),('diagnosis.json',diagnostics)]: (out/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['# 검색 평가 결과','', 'legacy_title은 5주차 점수(같은 기관 +3, 제목 단어 겹침)와 정렬을 현재 공통 필터/후보에 적용합니다. 과거 전체 운영 비교가 아닙니다.',
           '제목 토큰 겹침(title_overlap)은 새 비교 기준이며 기존 운영 코드를 재현한 결과가 아닙니다.',
           '차수 값 일치와 원문 검증은 다릅니다. 시간은 로컬 실행·모델 초기화·API를 포함합니다. 토큰은 검색 임베딩만 집계합니다.',
           '가중 RRF는 실험 옵션입니다. 독립 시험 성능이나 최종 판정 개선으로 해석하지 않습니다.','',
           '|방식|회수 연결|Micro Recall@5|오류|초|임베딩 토큰|','|---|---:|---:|---:|---:|---:|']
    for m,s in summary.items():
        metric='미완료' if s['errors'] else f"{s['micro_recall_at_5']:.1%}"
        lines.append(f"|{m}|{s['matched_links']}/{total}|{metric}|{s['errors']}|{s['elapsed_seconds']:.2f}|{s['embedding_tokens']}|")
    if len(docs)<=5:lines+=['','주의: 후보가 5건 이하이므로 Recall@5만으로 검색 구별 능력을 평가할 수 없습니다.']
    (out/'report.md').write_text('\n'.join(lines),encoding='utf-8');print('저장:',out)
if __name__=='__main__':main()
