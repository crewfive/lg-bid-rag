"""Graded R3 evaluation. Reads gold only; never activates a retrieval method."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path
from statistics import mean

METHODS = ('vector', 'bm25', 'hybrid', 'hybrid_weighted')

def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def norm(value):
    return ' '.join(str(value or '').split())

def fail(message):
    raise ValueError(message)

def grade(value):
    if isinstance(value, bool) or value not in (0, 1, 2):
        fail(f'등급은 0, 1, 2여야 합니다: {value!r}')
    return int(value)

def sheet_rows(book, name, required):
    if name not in book.sheetnames:
        fail(f'필수 시트 없음: {name}')
    iterator = iter(book[name].values)
    headers = list(next(iterator))
    if any(headers.count(key) != 1 for key in required):
        fail(f'{name}: 필수 열 누락 또는 중복: {required}')
    return [dict(zip(headers, row)) for row in iterator if any(v is not None for v in row)]

def query_filters(q):
    return {'mode': 'EVALUATION', 'target_posted_at': int(q['target_posted_at']),
            'target_business_group_id': q['target_business_group_id']}

def load_inputs(queries_path, workbook_path, documents_path, overlay_path=None):
    import openpyxl
    from rag.common import build_predicate
    with Path(queries_path).open(encoding='utf-8-sig', newline='') as f:
        queries = list(csv.DictReader(f))
    if len(queries) != 15 or len({q['query_id'] for q in queries}) != 15:
        fail('질문 15개와 고유 query_id를 유지해야 합니다.')
    if len({q['target_bid_no'] for q in queries}) != 15:
        fail('질문 공고번호 중복')
    for q in queries:
        if q.get('query_status') != '확정' or not norm(q.get('query_text')) or not norm(q.get('query_source_file')):
            fail('질문 문구·출처·확정 상태를 확인하세요: ' + q['query_id'])
    documents = read_json(documents_path)
    by_bid = {}; by_id = {}
    for d in documents:
        bid = d['metadata']['bid_no']
        if bid in by_bid or d['id'] in by_id:
            fail('엑셀의 공고번호만으로 문서를 구분할 수 없습니다. 중복 공고/문서 ID: ' + bid)
        by_bid[bid] = d; by_id[d['id']] = d
    book = openpyxl.load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        pairs = sheet_rows(book, '전체 판정', ['질문 공고', '후보 공고번호', '등급'])
        question_rows = sheet_rows(book, '질문', ['질문 공고', '검색 질문 문장'])
        condition_rows = sheet_rows(book, '후보 조건표', ['후보 공고번호', '확인 상태'])
    finally:
        book.close()
    question_texts = {}
    for row in question_rows:
        bid = row['질문 공고']
        if bid in question_texts: fail('엑셀 질문 중복: ' + bid)
        question_texts[bid] = row['검색 질문 문장']
    if set(question_texts) != {q['target_bid_no'] for q in queries}:
        fail('CSV와 엑셀의 질문 15개가 다릅니다.')
    conditions = {r['후보 공고번호']: r for r in condition_rows}
    if len(conditions) != len(condition_rows) or set(conditions) != set(by_bid):
        fail('후보 조건표와 문서 공고번호가 일치하지 않습니다.')
    allowed_status = ('검토 완료', '관호 확인(11/29, 상위5 판정표)')
    pending = [bid for bid, r in conditions.items() if r['확인 상태'] not in allowed_status]
    if pending: fail('후보 조건 검수 미완료: ' + ', '.join(pending))
    labels = {q['target_bid_no']: {} for q in queries}
    for row in pairs:
        qbid, bid = row['질문 공고'], row['후보 공고번호']
        if qbid not in labels or bid not in by_bid: fail('정답의 질문/후보 공고번호가 입력 자료에 없음')
        if bid in labels[qbid]: fail('중복 정답 쌍: ' + qbid + '/' + bid)
        labels[qbid][bid] = grade(row['등급'])
    for q in queries:
        predicate = build_predicate(query_filters(q), source='R3')
        expected = {bid for bid, d in by_bid.items() if predicate(d['metadata'])}
        actual = set(labels[q['target_bid_no']])
        if actual != expected:
            fail(f"필터 통과 후보와 정답 범위 불일치: {q['query_id']}, 누락={sorted(expected-actual)}, 초과={sorted(actual-expected)}")
    changed = {q['query_id'] for q in queries if norm(q['query_text']) != norm(question_texts[q['target_bid_no']])}
    overlay = read_json(overlay_path) if overlay_path else None
    if overlay is not None:
        if overlay.get('status') != 'approved' or overlay.get('ready_for_evaluation') is not True:
            fail('학자금 정답 JSON은 검수 대기 상태입니다. 승인 전에는 평가할 수 없습니다.')
        sources = overlay.get('source_files', {})
        if sources.get('gold_workbook', {}).get('sha256') != digest(workbook_path):
            fail('승인 JSON의 기준 엑셀 해시가 다릅니다.')
        if sources.get('updated_queries', {}).get('sha256') != digest(queries_path):
            fail('승인 JSON의 기준 질문 CSV 해시가 다릅니다.')
        if sources.get('documents_snapshot', {}).get('sha256') != digest(documents_path):
            fail('승인 JSON의 기준 문서 해시가 다릅니다.')
        oq = overlay.get('updated_query', {})
        qid = oq.get('query_id')
        if qid != 'R3Q:R26BK01547046:000': fail('이 추가 승인 JSON은 학자금 질문 전용입니다.')
        q = next((q for q in queries if q['query_id'] == qid), None)
        if q is None or oq != q: fail('승인 JSON과 평가 질문의 내용/필터가 다릅니다.')
        rows = overlay.get('records', []); new = {}
        for r in rows:
            bid = r.get('candidate_bid_no')
            if r.get('query_id') != qid or bid in new or bid not in labels[q['target_bid_no']]:
                fail('승인 JSON의 질문/후보 중복 또는 범위 오류')
            if r.get('review_status') != 'approved': fail('승인되지 않은 정답 쌍: ' + str(bid))
            d = by_bid[bid]
            if r.get('candidate_id') != d['id'] or r.get('candidate_bid_ord') != d['metadata'].get('bid_ord'):
                fail('승인 JSON의 문서 ID/차수 불일치: ' + bid)
            new[bid] = grade(r.get('final_grade'))
        if set(new) != set(labels[q['target_bid_no']]): fail('학자금 전체 후보에 대한 승인 등급이 필요합니다.')
        labels[q['target_bid_no']] = new
        changed.discard(qid)
    if changed:
        fail('질문이 엑셀 정답의 기준 문장과 다릅니다. 변경 질문의 승인 정답이 필요합니다: ' + ', '.join(sorted(changed)))
    return queries, documents, labels

def score_query(results, labels, documents_by_bid, k=5):
    seen = set()
    for hit in results:
        m = hit.get('metadata', {}); bid = m.get('bid_no')
        if bid in seen: fail('검색 결과 중복 공고: ' + str(bid))
        seen.add(bid)
        if bid not in labels: fail('미판정/필터 밖 검색 결과: ' + str(bid))
        d = documents_by_bid[bid]
        if hit.get('id') != d['id'] or m.get('bid_ord') != d['metadata'].get('bid_ord'):
            fail('검색 결과 ID/차수와 평가 문서 불일치: ' + bid)
    top = results[:k]; denominator = min(k, len(labels))
    metrics = {}
    for name, threshold in [('related', 1), ('strict', 2)]:
        relevant = sum(g >= threshold for g in labels.values())
        hits = sum(labels[h['metadata']['bid_no']] >= threshold for h in top)
        metrics[name] = {'relevant': relevant, 'hits': hits,
            'recall_at_5': hits / relevant if relevant else None,
            'capped_recall_at_5': hits / min(k, relevant) if relevant else None,
            'precision_at_5': hits / denominator if denominator else 0.0,
            'precision_fixed5': hits / k,
            'precision_denominator': denominator, 'hit_at_5': int(hits > 0)}
    return {'returned_at_5': len(top), 'candidate_count': len(labels), 'metrics': metrics}

def aggregate(records, expected=15):
    if len(records) != expected or len({r['query_id'] for r in records}) != expected:
        fail('방식별 질문 결과 누락 또는 중복')
    errors = sum(r['status'] != 'success' for r in records)
    if errors:
        return {'status': 'incomplete', 'query_count': expected, 'errors': errors, 'metrics': None}
    out = {}
    for name in ('related', 'strict'):
        ms = [r['scored']['metrics'][name] for r in records]
        eligible = [m for m in ms if m['relevant'] > 0]
        total = sum(m['relevant'] for m in ms); hits = sum(m['hits'] for m in ms)
        out[name] = {'recall_query_count': len(eligible), 'precision_query_count': expected,
            'macro_recall_at_5': mean(m['recall_at_5'] for m in eligible) if eligible else None,
            'macro_capped_recall_at_5': mean(m['capped_recall_at_5'] for m in eligible) if eligible else None,
            'macro_precision_at_5': mean(m['precision_at_5'] for m in ms),
            'macro_precision_fixed5': mean(m['precision_fixed5'] for m in ms),
            'micro_recall_at_5': hits/total if total else None,
            'hit_query_count': sum(m['hit_at_5'] for m in ms), 'retrieved_relevant': hits, 'total_relevant': total}
    return {'status': 'complete', 'query_count': expected, 'errors': 0, 'metrics': out}

def validate_saved(records, queries, methods):
    qs = {q['query_id']: q for q in queries}; found = {}
    for record in records:
        method, qid = record.get('method'), record.get('query_id')
        if method not in methods: continue
        if qid not in qs or (method, qid) in found: fail('저장 검색 결과의 질문 누락/중복/범위 오류')
        q = qs[qid]
        if norm(record.get('query')) != norm(q['query_text']) or record.get('filters') != query_filters(q):
            fail('저장 검색 결과의 질문 문구/필터가 현재 질문과 다릅니다: ' + qid)
        if record.get('status') not in ('success', 'error'): fail('알 수 없는 검색 상태')
        if record['status'] == 'success' and not isinstance(record.get('results'), list): fail('검색 결과 목록 없음')
        found[(method, qid)] = record
    if set(found) != {(m, q) for m in methods for q in qs}: fail('방식별 15개 질문 결과가 필요합니다.')
    return [found[(m, q['query_id'])] for m in methods for q in queries]

def live_records(queries, documents, manifest_path, methods, vector_weight, bm25_weight):
    import chromadb
    from rag.common import chroma_path, RetrievalError
    from rag.r3 import retrieve
    manifest = read_json(manifest_path)
    path = chroma_path('R3')
    if not (path/'chroma.sqlite3').is_file(): fail('R3 Chroma DB가 없습니다.')
    collection = chromadb.PersistentClient(path=str(path)).get_collection(manifest['collection_name'], embedding_function=None)
    stored = collection.get(include=['documents', 'metadatas'])
    actual = {i: (t,m) for i,t,m in zip(stored['ids'], stored['documents'], stored['metadatas'])}
    expected = {d['id']: (d['text'],d['metadata']) for d in documents}
    if actual != expected: fail('색인과 평가 문서의 본문/metadata가 일치하지 않습니다.')
    for method in methods:
        for q in queries:
            rec = {'method':method, 'query_id':q['query_id'], 'query':q['query_text'], 'filters':query_filters(q)}
            trace = {}
            try:
                hits = retrieve(q['query_text'], rec['filters'], top_k=20, pool_size=20,
                    method=method, manifest_path=manifest_path, vector_weight=vector_weight,
                    bm25_weight=bm25_weight, trace=trace)
                rec.update(status='success', results=hits, trace=trace)
            except RetrievalError as e:
                rec.update(status='error', error=e.to_state())
            yield rec

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--queries', type=Path, required=True)
    ap.add_argument('--gold-xlsx', type=Path, required=True)
    ap.add_argument('--documents', type=Path, required=True)
    ap.add_argument('--approved-overlay', type=Path)
    mode=ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--details', type=Path, help='Rescore saved retrieval without API calls')
    mode.add_argument('--manifest', type=Path, help='Run actual retrieval with this index manifest')
    ap.add_argument('--run-summary', type=Path, help='Required with --details for source hashes/weights')
    ap.add_argument('--methods', nargs='+', choices=METHODS, default=list(METHODS))
    ap.add_argument('--vector-weight', type=float, default=1.0)
    ap.add_argument('--bm25-weight', type=float, default=2.0)
    ap.add_argument('--output-root', type=Path, required=True)
    args=ap.parse_args(argv)
    if len(set(args.methods)) != len(args.methods): fail('검색 방식 중복')
    import math
    if not all(math.isfinite(x) and x > 0 for x in [args.vector_weight,args.bm25_weight]): fail('가중치는 양의 유한수여야 합니다.')
    queries, documents, labels=load_inputs(args.queries,args.gold_xlsx,args.documents,args.approved_overlay)
    paths={'queries':args.queries,'gold':args.gold_xlsx,'documents':args.documents}
    if args.approved_overlay: paths['approved_overlay']=args.approved_overlay
    weights={'vector_weight':args.vector_weight,'bm25_weight':args.bm25_weight}
    if args.details:
        if not args.run_summary: fail('--details에는 --run-summary가 필요합니다.')
        prior=read_json(args.run_summary)
        for key in ['documents','queries']:
            if prior.get('hashes',{}).get(key) != digest(paths[key]): fail('저장 평가 summary의 입력 해시 불일치: '+key)
        if prior.get('top_k') != 5 or prior.get('pool_size') != 20: fail('저장 평가의 top_k/pool_size가 다릅니다.')
        weights={k:prior[k] for k in weights}
        records=validate_saved(read_json(args.details),queries,args.methods)
        paths.update(details=args.details,run_summary=args.run_summary)
        mode_name='saved_results_rescore'
    else:
        if args.run_summary: fail('--run-summary는 --details와 함께만 사용합니다.')
        paths['manifest']=args.manifest
        records=live_records(queries,documents,args.manifest,args.methods,**weights)
        mode_name='live_retrieval'
    args.output_root.mkdir(parents=True,exist_ok=True)
    out=args.output_root/('r3_expanded_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir()
    snapshots=out/'inputs';snapshots.mkdir()
    hashes={}
    for key,path in paths.items():
        raw=path.read_bytes();hashes[key]=hashlib.sha256(raw).hexdigest()
        (snapshots/(key+path.suffix)).write_bytes(raw)
    by_bid={d['metadata']['bid_no']:d for d in documents}
    qmap={q['query_id']:q for q in queries}; completed=[]
    # Write incrementally so a later search failure does not erase earlier logs.
    for rec in records:
        r=dict(rec)
        if r['status']=='success':
            r['scored']=score_query(r['results'],labels[qmap[r['query_id']]['target_bid_no']],by_bid)
        completed.append(r)
        (out/'details.json').write_text(json.dumps(completed,ensure_ascii=False,indent=2),encoding='utf-8')
    methods={m:aggregate([r for r in completed if r['method']==m]) for m in args.methods}
    result={'mode':mode_name,'evaluation_type':'소규모 개발 평가; Agent 최종 판단 정확도 아님',
        'question_count':15,'judged_pairs':sum(len(x) for x in labels.values()),'hashes':hashes,
        'top_k':5,'pool_size':20,**weights,'definitions':{
            'recall':'hits / all relevant; macro averages only queries with relevant gold',
            'capped_recall':'hits / min(5, all relevant); same formula as workbook',
            'precision':'hits / min(5, eligible candidates); average all 15 queries; no candidates -> 0',
            'precision_fixed5':'hits / 5; average all 15 queries',
            'errors':'Any search error invalidates all aggregate metrics for that method',
            'zero_relevance':'Successful search with no relevant gold is retained for Precision and Hit, excluded from Recall',
            'strict':'grade 2; not ordinal matching or final eligibility accuracy'},'methods':methods}
    (out/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['# R3 확장 정답 평가','',f'실행 구분: {mode_name}',
        '저장 결과 재채점은 검색 재실행이 아닙니다. 질문·정답이 달라진 이전 수치와 직접 성능 개선으로 비교하지 않습니다.','',
        'Recall: 전체 정답 수를 분모로 사용. Capped Recall: min(5, 정답 수)를 분모로 사용. 정답 있는 질문만 평균.',
        'Precision: min(5, 필터 통과 후보 수)를 분모로 사용. 질문 15개 평균. 별도 fixed5 지표는 summary.json 참조.',
        '관련은 등급 1 이상, 세부 일치는 등급 2. 두 등급의 Recall 평균 질문 수를 따로 계산합니다.','',
        '|방식|등급|Recall 질문 수|Recall@5|Capped Recall@5|Precision@5|Hit 질문 수/15|',
        '|---|---|---:|---:|---:|---:|---:|']
    fmt=lambda x:'해당 없음' if x is None else f'{x:.2%}'
    for m,s in methods.items():
        if s['status']!='complete': lines.append(f'|{m}|오류 {s["errors"]}건|—|미완료|미완료|미완료|—|');continue
        for label,v in s['metrics'].items():
            lines.append(f'|{m}|{label}|{v["recall_query_count"]}|{fmt(v["macro_recall_at_5"])}|{fmt(v["macro_capped_recall_at_5"])}|{fmt(v["macro_precision_at_5"])}|{v["hit_query_count"]}/15|')
    (out/'report.md').write_text('\n'.join(lines),encoding='utf-8')
    print('저장:',out)
    if any(s['status']!='complete' for s in methods.values()): return 2
    return 0

if __name__=='__main__':
    try:
        raise SystemExit(main())
    except ValueError as exc:
        raise SystemExit('평가 중단: '+str(exc))
