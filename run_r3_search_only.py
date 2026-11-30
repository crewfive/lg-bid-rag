"""Run four R3 searches with updated queries, without scoring pending gold.

Place this file in the repository root. It does not rebuild or activate indexes.
The saved details.json and summary.json can later be passed to
 evaluate_r3_expanded.py --details ... --run-summary ... with approved gold.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

METHODS = ('vector', 'bm25', 'hybrid', 'hybrid_weighted')

def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

def read_queries(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    if len(rows) != 15 or len({r['query_id'] for r in rows}) != 15:
        raise ValueError('고유한 질문 15개가 필요합니다.')
    for r in rows:
        if r.get('query_status') != '확정' or not r.get('query_text', '').strip() or not r.get('query_source_file', '').strip():
            raise ValueError('질문/출처/확정 상태 확인 필요: ' + r['query_id'])
    return rows

def collect(queries, retrieve, retrieval_error, out, manifest, base_summary):
    records = []
    summary = dict(base_summary, status='running', completed_calls=0, errors=0,
                   methods={}, metrics=None)
    write_json(out/'summary.json', summary)
    for method in METHODS:
        for q in queries:
            filters = {'mode':'EVALUATION', 'target_posted_at':int(q['target_posted_at']),
                       'target_business_group_id':q['target_business_group_id']}
            rec = {'method':method, 'query_id':q['query_id'], 'query':q['query_text'], 'filters':filters}
            trace = {}
            try:
                result = retrieve(q['query_text'], filters, top_k=20, pool_size=20,
                                  method=method, manifest_path=manifest,
                                  vector_weight=1.0, bm25_weight=2.0, trace=trace)
                rec.update(status='success', results=result, trace=trace)
            except retrieval_error as exc:
                rec.update(status='error', error=exc.to_state(), trace=trace)
            records.append(rec)
            write_json(out/'details.json', records)
            summary['completed_calls'] = len(records)
            summary['errors'] = sum(r['status']=='error' for r in records)
            summary['methods'] = {m:{'completed_queries':sum(r['method']==m for r in records),
                                    'errors':sum(r['method']==m and r['status']=='error' for r in records)}
                                  for m in METHODS}
            if rec['status']=='error':
                summary['status']='incomplete'
                write_json(out/'summary.json', summary)
                print('검색 오류로 중단. 완료한 결과와 오류는 보존했습니다:', out)
                return 2
            write_json(out/'summary.json', summary)
            print(method, q['query_id'], 'success', len(result))
    summary['status']='complete'
    write_json(out/'summary.json', summary)
    (out/'README.md').write_text(
        '# R3 실제 재검색 결과\n\n질문 15개 × 네 방식의 실제 검색 결과입니다. 정답 채점은 수행하지 않았습니다.\n'
        '학자금 정답 승인 후 evaluate_r3_expanded.py에 이 폴더의 details.json과 summary.json을 전달하세요.\n'
        '질문 CSV와 문서 JSON은 이 실행에 사용한 것과 바이트가 같아야 합니다. inputs 폴더에 사본을 보존했습니다.\n'
        '가중 hybrid는 vector 1 : BM25 2입니다. top20을 저장했으며 추후 점수는 상위5로 계산합니다.\n'
        '기본 검색 방식, 활성 설정, 정답, 기존 결과는 변경하지 않았습니다.\n', encoding='utf-8')
    print('검색 완료: 60회. 정답 채점은 미실행. 저장:', out)
    return 0

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--queries',type=Path,required=True)
    ap.add_argument('--documents',type=Path,required=True)
    ap.add_argument('--manifest',type=Path,required=True)
    ap.add_argument('--output-root',type=Path,required=True)
    args=ap.parse_args(argv)
    queries=read_queries(args.queries)
    documents=load(args.documents); manifest=load(args.manifest)
    from rag.common import chroma_path, RetrievalError, build_predicate
    from rag.r3 import retrieve
    import chromadb
    if len({d['id'] for d in documents}) != len(documents):
        raise ValueError('문서 ID 중복')
    for q in queries:
        build_predicate({'mode':'EVALUATION','target_posted_at':int(q['target_posted_at']),
                         'target_business_group_id':q['target_business_group_id']},source='R3')
    path=chroma_path('R3')
    if not (path/'chroma.sqlite3').is_file():
        raise ValueError('R3 Chroma DB가 없습니다. 사용자 PC의 색인 경로를 확인하세요.')
    collection=chromadb.PersistentClient(path=str(path)).get_collection(manifest['collection_name'],embedding_function=None)
    stored=collection.get(include=['documents','metadatas'])
    actual={i:(t,m) for i,t,m in zip(stored['ids'],stored['documents'],stored['metadatas'])}
    expected={d['id']:(d['text'],d['metadata']) for d in documents}
    if actual!=expected:
        raise ValueError('기존 평가 문서와 색인의 본문/metadata 불일치. 임의로 색인을 덮어쓰지 말고 버전을 확인하세요.')
    out=args.output_root/('r3_search_only_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir(parents=True); (out/'inputs').mkdir()
    hashes={}
    for name,p in [('queries',args.queries),('documents',args.documents),('manifest',args.manifest)]:
        raw=p.read_bytes();hashes[name]=hashlib.sha256(raw).hexdigest()
        (out/'inputs'/(name+'_snapshot'+p.suffix)).write_bytes(raw)
    summary={'mode':'live_search_without_scoring','evaluation_type':'실제 검색 결과 수집; 승인 정답 채점 미실행',
             'question_count':15,'expected_calls':60,'top_k':5,'stored_top_k':20,'pool_size':20,
             'vector_weight':1.0,'bm25_weight':2.0,'hashes':hashes,'gold_used':False}
    return collect(queries,retrieve,RetrievalError,out,args.manifest,summary)

if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (ValueError,FileNotFoundError,ModuleNotFoundError) as exc:
        raise SystemExit('실행 중단: '+str(exc))
