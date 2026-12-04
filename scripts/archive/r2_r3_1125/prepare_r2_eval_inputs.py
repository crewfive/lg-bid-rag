"""Prepare seven approved links; questions must be authored from target originals."""
import csv,json
from pathlib import Path
from datetime import datetime
from openpyxl import load_workbook
from rag.paths import data_path

def main():
    root=Path(__file__).resolve().parents[3]  # 저장소 루트
    wb=load_workbook(root/'정답파일_공유/R2_유사공고_정답근거.xlsx',read_only=True,data_only=True)
    it=wb['정답표'].values;heads=next(it);rows=[dict(zip(heads,r)) for r in it if r[0]];wb.close()
    gold={};queries={}
    for r in rows:
        bid=str(r['평가_공고번호']).strip();order=str(r['평가_차수']).zfill(3);qid=f'R2Q:{bid}:{order}'
        gold.setdefault(qid,{'query_id':qid,'target_bid_no':bid,'target_bid_ord':order,'links':[]})['links'].append({'link_id':r['연결_ID'],'candidate_bid_no':r['후보_공고번호'],'candidate_bid_ord':str(r['후보_차수']).zfill(3)})
        queries[qid]={'query_id':qid,'target_bid_no':bid,'target_bid_ord':order,'target_title':r['평가_공고명'],'target_agency':'','target_posted_at':r['평가_posted_at'],'target_business_group_id':r['평가_사업그룹'],'query_text':'','query_source_file':'','query_source_location':'','query_status':'미작성'}
    out=data_path('processed')/('r2_eval_inputs_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));out.mkdir()
    with (out/'r2_eval_queries.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,list(next(iter(queries.values()))));w.writeheader();w.writerows(queries.values())
    (out/'r2_eval_gold.json').write_text(json.dumps(list(gold.values()),ensure_ascii=False,indent=2),encoding='utf-8')
    print('저장:',out,'질문:',len(queries),'연결:',sum(len(g['links']) for g in gold.values()))
    print('원문 기반 질문·출처를 작성하고 확정하세요. 정답 이유를 검색 질문에 복사하지 마세요.')
if __name__=='__main__':main()
