"""Select R3 defaults atomically. Default is a read-only check; --apply writes."""
import argparse
import copy
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path


def updated_config(config, method, evaluation=None):
    updated=copy.deepcopy(config)
    entry=updated['sources']['R3']
    entry.update(method=method,vector_weight=1.0,bm25_weight=2.0 if method=='hybrid_weighted' else 1.0)
    entry['selection_note']='시점 가정 적용 개발 예비 측정에 따른 기본 방식; Agent 참고 정보 승인과 무관'
    if evaluation:entry['selection_evaluation']=evaluation
    else:entry.pop('selection_evaluation',None)
    updated['search_selection_updated_at']=datetime.now().astimezone().isoformat()
    return updated


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-root',type=Path,required=True)
    ap.add_argument('--method',choices=['hybrid_weighted','hybrid'],default='hybrid_weighted')
    ap.add_argument('--evaluation-dir',type=Path)
    ap.add_argument('--apply',action='store_true')
    a=ap.parse_args();root=a.data_root.resolve()
    os.environ['RAG_DATA_ROOT']=str(root)
    os.environ.setdefault('RAG_CHROMA_PATH',str(root/'chroma'))
    from rag.retrieval_config import load_active,within_root,sha256,CONFIG_NAME
    from rag.final_checks import verify_index
    target=root/'processed'/CONFIG_NAME;before=target.read_bytes();conf=load_active(root)
    entry=conf['sources']['R3'];proof=None
    if a.method=='hybrid_weighted':
        if a.evaluation_dir is None:raise ValueError('--evaluation-dir에 검토 반영 재채점 결과 폴더를 지정하세요.')
        run=a.evaluation_dir.resolve();run.relative_to(root)
        summary=json.loads((run/'summary.json').read_text(encoding='utf-8-sig'))
        m=summary['methods']['hybrid_weighted']
        if m['status']!='complete' or m['errors'] or summary['question_count']!=15:
            raise ValueError('완료된 15질문 가중 평가가 아닙니다.')
        if summary.get('vector_weight')!=1 or summary.get('bm25_weight')!=2:
            raise ValueError('평가 가중치가 1:2가 아닙니다.')
        if summary['hashes']['documents']!=entry['documents_sha256']:
            raise ValueError('평가 문서와 현재 활성 문서가 다릅니다.')
        # Verify all scoring input snapshots, including approved gold.
        for name,digest in summary['hashes'].items():
            files=list((run/'inputs').glob(name+'.*'))
            if len(files)!=1 or sha256(files[0])!=digest:raise ValueError('평가 입력 해시 불일치: '+name)
        proof={'directory':run.relative_to(root).as_posix(),'summary_sha256':sha256(run/'summary.json')}
    verify_index(within_root(root,entry['manifest']),within_root(root,entry['documents']),'R3')
    new=updated_config(conf,a.method,proof)
    assert new['sources']['R2']==conf['sources']['R2']
    print('R3:',entry['method'],'->',a.method,'vector=1, BM25=',new['sources']['R3']['bm25_weight'])
    if not a.apply:
        print('검사 완료. 파일 미변경. 적용하려면 같은 명령에 --apply를 추가하세요.');return
    if target.read_bytes()!=before:raise ValueError('검사 중 활성 설정이 변경되었습니다.')
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    backup=target.with_name(target.stem+'.before_r3_selection_'+stamp+'.json')
    backup.write_bytes(before)
    tmp=target.with_name(target.name+'.'+stamp+'.tmp')
    tmp.write_text(json.dumps(new,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,target)
    try:load_active(root)
    except Exception:
        tmp.write_bytes(before);os.replace(tmp,target);raise
    print('적용 완료:',target,'\n이전 설정 백업:',backup)
    print('기본 호출 검사는 python -m scripts.retrieval.check_r3_selected_default로 수행하세요.')

if __name__=='__main__':main()
