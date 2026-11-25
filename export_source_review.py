"""Export missing provenance for human review. Never infers verified ordinal from a folder."""
import argparse,csv,json
from datetime import datetime
from pathlib import Path
from rag.evaluation_tools import provenance
from rag.paths import data_path

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--input',type=Path,default=data_path('processed/r3_documents_reviewed.json'));args=ap.parse_args()
    docs=json.loads(args.input.read_text(encoding='utf-8-sig'))
    p=args.input.with_name('source_review_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.csv')
    rows=[]
    for d in docs:
        m=d['metadata'];pr=provenance(m)
        rows.append({'id':d['id'],'bid_no':m['bid_no'],**pr,'text':d['text'],
           'review_required':pr['bid_ord_status']=='검토 필요' or not pr['evidence_verified'],
           'review_note':''})
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,list(rows[0]));w.writeheader();w.writerows(rows)
    print('검토표:',p,'확인 필요:',sum(r['review_required'] for r in rows))
if __name__=='__main__':main()
