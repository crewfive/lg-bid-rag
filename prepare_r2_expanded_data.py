"""Merge individually reviewed source summaries. No gold reasons are read."""
import argparse,csv,hashlib,json
from pathlib import Path
from datetime import datetime
from rag.paths import data_path
from rag.common import prepare_leak_metadata
FIELDS=['bid_no','bid_ord','title','agency','posted_at','known_at','business_group_id','summary','source_file','evidence_location','review_status','known_at_basis','bid_ord_basis']
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--additions',type=Path);args=ap.parse_args()
    base=data_path('processed');out=base/('r2_expanded_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));out.mkdir()
    if args.additions is None:
        with (out/'candidate_additions.csv').open('w',encoding='utf-8-sig',newline='') as f:csv.DictWriter(f,FIELDS).writeheader()
        print('원문 기반 후보 작성표:',out/'candidate_additions.csv');return
    docs=json.loads((base/'r2_smoke_documents.json').read_text(encoding='utf-8-sig'))
    existing={(d['metadata']['bid_no'],str(d['metadata'].get('bid_ord',''))) for d in docs}
    with args.additions.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
    if not rows:raise ValueError('추가 후보 없음')
    for row in rows:
        if any(not row.get(k,'').strip() for k in FIELDS) or row['review_status']!='확정':raise ValueError('필수값/원문 검토 미완료: '+row.get('bid_no',''))
        if not (len(row['bid_ord'])==3 and row['bid_ord'].isdigit()):raise ValueError('차수는 확인된 3자리 숫자')
        key=(row['bid_no'],row['bid_ord'])
        if key in existing:raise ValueError('중복 후보: '+str(key))
        source=(data_path('documents')/row['source_file']).resolve()
        if not source.is_relative_to(data_path('documents').resolve()) or not source.is_file():raise ValueError('원문 파일 없음/경로 오류: '+str(source))
        meta=prepare_leak_metadata(row['posted_at'],row['known_at'],row['business_group_id'])
        meta.update({k:row[k] for k in ['bid_no','bid_ord','title','agency','source_file','evidence_location','known_at_basis','bid_ord_basis']})
        meta.update(source='R2',content_type='원문 기반 과업 요약',source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
        docs.append({'id':f"R2:{row['bid_no']}:{row['bid_ord']}",'text':f"공고명: {row['title']}\n과업 요약: {row['summary']}",'metadata':meta})
        existing.add(key)
    p=out/'r2_documents.json';p.write_text(json.dumps(docs,ensure_ascii=False,indent=2),encoding='utf-8');print('저장:',p,'문서:',len(docs))
if __name__=='__main__':main()
