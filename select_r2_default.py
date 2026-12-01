"""Validate the existing 106-document index and select R2 weighted RRF, without rebuilding.
Default is read-only. --apply changes only the R2 active pointer after verification.
"""
import argparse
import copy
import csv
import json
import os
from pathlib import Path
from datetime import datetime
from rag.retrieval_config import sha256, load_active, within_root, load_reference_records, CONFIG_NAME

EXPECTED_DOCUMENTS = '2d4f27201373b273bc232d77060d152819d25da17423ff52d7c6acbf9ed4b172'
METHODS = {'vector', 'bm25', 'hybrid', 'hybrid_weighted'}
EXPECTED_DETAILS = '75782b8afb7ad750806c8673433cca4c920e4a09edd546c96fa7ed6e0a574144'
EXPECTED_RESCORE = '162f94957e7dc19f5a442295f4dee46563195b0233860a0bb652f9c58cabbf4e'
EXPECTED_REFERENCE = '96cb37407e722f4684f5358eb427c1d55f44342ff175ad39ce3204e37d85f398'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def validate_evaluation(run, rescore, reference):
    from rag.common import build_predicate
    summary = read(run / 'summary.json')
    if (summary['question_count'], summary['completed_calls'], summary['errors'], summary['stored_top_k'], summary['pool_size'], summary['vector_weight'], summary['bm25_weight']) != (7, 28, 0, 20, 20, 1.0, 2.0):
        raise ValueError('평가 조건 불일치')
    for name, digest in summary['hashes'].items():
        path = run / (name + '_snapshot' + ('.csv' if name == 'queries' else '.json'))
        if sha256(path) != digest:
            raise ValueError('평가 스냅샷 해시 불일치: ' + name)
    documents = run / 'documents_snapshot.json'
    if sha256(documents) != EXPECTED_DOCUMENTS:
        raise ValueError('106건 평가 문서 해시 불일치')
    docs = read(documents)
    by_id = {d['id']: d for d in docs}
    if len(docs) != 106 or len(by_id) != 106:
        raise ValueError('문서 수 또는 ID 불일치')
    with (run / 'queries_snapshot.csv').open(encoding='utf-8-sig', newline='') as f:
        qs = {q['query_id']: q for q in csv.DictReader(f)}
    if sha256(run / 'details.json') != EXPECTED_DETAILS or sha256(rescore) != EXPECTED_RESCORE or sha256(reference) != EXPECTED_REFERENCE:
        raise ValueError('검산 대상 원본 결과/검산/분야 참고 파일 해시 불일치')
    details = read(run / 'details.json')
    if len(qs) != 7 or len(details) != 28 or {(r['query_id'],r['method']) for r in details} != {(q,m) for q in qs for m in METHODS}:
        raise ValueError('질문/검색 방식 실행 기록 불일치')
    for r in details:
        q = qs[r['query_id']]
        filters = dict(mode='EVALUATION', target_posted_at=int(q['target_posted_at']), target_business_group_id=q['target_business_group_id'])
        keep = build_predicate(filters, source='R2')
        if r['status'] != 'success' or r['filters'] != filters or r['query'] != q['query_text'] or len(r['results']) != 20:
            raise ValueError('검색 실행 기록 불일치')
        ids = [item['id'] for item in r['results']]
        if len(set(ids)) != 20 or any(i not in by_id or not keep(by_id[i]['metadata']) for i in ids):
            raise ValueError('검색 ID 또는 필터 위반')
    evidence = read(rescore)
    if evidence['documents_sha256'] != EXPECTED_DOCUMENTS or evidence['gold_pairs'] != 564 or evidence['grades'] != {'2':70,'1':117,'0':377}:
        raise ValueError('검산 파일 불일치')
    expected = (29/35, 0.5928571428571429, 29/35, 16/35)
    score = evidence['scores']['hybrid_weighted']
    actual = tuple(score[k] for k in ('recall_related_capped','recall_exact_capped','precision_related','precision_exact'))
    if any(abs(a-b)>1e-12 for a,b in zip(actual,expected)):
        raise ValueError('검산 점수 불일치')
    records, reference_hash = load_reference_records(reference, 'R2', EXPECTED_DOCUMENTS)
    if len(records)!=17 or any(i not in by_id or r['bid_no']!=by_id[i]['metadata']['bid_no'] or r['bid_ord']!=by_id[i]['metadata']['bid_ord'] for i,r in records.items()):
        raise ValueError('분야 참고 ID/차수 불일치')
    return documents, reference_hash


def update_config(conf, root, run, manifest, documents, rescore, reference, inventory):
    new = copy.deepcopy(conf)
    entry = new['sources']['R2']
    entry.update(method='hybrid_weighted', vector_weight=1.0, bm25_weight=2.0, top_k=5, pool_size=20,
                 manifest=manifest.relative_to(root).as_posix(), manifest_sha256=sha256(manifest),
                 documents=documents.relative_to(root).as_posix(), documents_sha256=sha256(documents),
                 evaluation=run.relative_to(root).as_posix(), collection=inventory['collection'],
                 selection_evaluation={'directory':run.relative_to(root).as_posix(), 'summary_sha256':sha256(run/'summary.json'), 'rescore_sha256':sha256(rescore)},
                 selection_note='106건/7질문/564쌍 검토 반영 개발 평가; 가중 RRF 1:2',
                 reference_file=reference.relative_to(root).as_posix(), reference_sha256=sha256(reference))
    new['search_selection_updated_at'] = datetime.now().astimezone().isoformat()
    assert new['sources']['R3'] == conf['sources']['R3']
    return new


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('data-root','evaluation-dir','manifest','rescore','reference'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--apply',action='store_true')
    a=p.parse_args(); root=a.data_root.resolve()
    os.environ['RAG_DATA_ROOT']=str(root)
    os.environ.setdefault('RAG_CHROMA_PATH',str(root/'chroma'))
    run,manifest,rescore,reference=[v.resolve() for v in (a.evaluation_dir,a.manifest,a.rescore,a.reference)]
    for f in (run,manifest,reference): f.relative_to(root)
    target=root/'processed'/CONFIG_NAME
    before=target.read_bytes();conf=load_active(root)
    if conf['sources']['R3']['method']!='hybrid_weighted':
        raise ValueError('기존 R3 가중 설정이 아닙니다. 먼저 기존 R3 적용 상태를 확인하세요.')
    docs, ref_hash=validate_evaluation(run,rescore,reference)
    from rag.final_checks import verify_index
    inventory=verify_index(manifest,docs,'R2')
    if inventory['count']!=106:raise ValueError('실제 색인 문서 수 불일치')
    new=update_config(conf,root,run,manifest,docs,rescore,reference,inventory)
    print('R2:',conf['sources']['R2']['method'],'-> hybrid_weighted 1:2 /',inventory['collection'],'106 docs')
    print('R3 preserved; reference:',ref_hash)
    if not a.apply:
        print('CHECK ONLY: no files changed. Add --apply to activate.');return
    if target.read_bytes()!=before:raise ValueError('검사 중 활성 설정이 변경되었습니다.')
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    backup=target.with_name(target.stem+'.before_r2_selection_'+stamp+'.json');backup.write_bytes(before)
    tmp=target.with_name(target.name+'.'+stamp+'.tmp');tmp.write_text(json.dumps(new,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,target)
    try:
        load_active(root)
        from rag.retrieval_config import r2_search_defaults
        assert r2_search_defaults()==('hybrid_weighted',1.0,2.0)
    except Exception:
        tmp.write_bytes(before);os.replace(tmp,target);raise
    print('APPLIED:',target,'BACKUP:',backup)

if __name__=='__main__':main()
