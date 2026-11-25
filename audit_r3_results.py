"""Offline audit of frozen evaluation results. No API or index writes."""
import argparse,csv,hashlib,json
from pathlib import Path
from datetime import datetime
from collections import Counter
from rag.paths import data_path
from rag.evaluation_tools import diagnose

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--run',type=Path,required=True)
    ap.add_argument('--documents',type=Path,default=data_path('processed/r3_documents_reviewed.json'))
    args=ap.parse_args()
    details=load(args.run/'details.json');docs=load(args.documents)
    extras={}
    for p in sorted(args.run.glob('rank_diagnosis_*/retrieved_top20.json')):
        for r in load(p):
            if r.get('top5_same') is not True:raise ValueError('기존 상위5건 불일치 진단 파일')
            extras[(r['query_id'],r['method'])]=r
    rows=[];cards=[]
    for d in details:
        if d.get('status')!='success': continue
        key=(d['query_id'],d['method']); expanded=extras.get(key)
        results=expanded['results'] if expanded else d['results']
        if expanded and ([x['id'] for x in results[:5]] != [x['id'] for x in d['results']]):
            raise ValueError('실제 상위5건 ID 불일치')
        for link in d['gold_links']:
            r=diagnose(link,docs,d['filters'],results)
            r.update(query_id=d['query_id'],method=d['method'],searched_depth=20 if expanded else 5)
            rows.append(r)
        cards.append({'query_id':d['query_id'],'method':d['method'],'query':d['query'],
                      'filters':d['filters'],'results':results})
    out=args.run/('audit_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));out.mkdir()
    (out/'diagnosis.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    fields=['query_id','method','link_id','candidate_bid_no','rank','ordinal_rank','reason','input_count','eligible_count','searched_depth']
    with (out/'diagnosis.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
    lines=['# R3 기존 결과 진단','',
      '기존 질문·검색 순위 유지. 현재 JSON과의 대조이며 당시 색인 존재 여부는 이 오프라인 검사로 확정하지 않습니다.',
      '차수 일치는 기재값 비교이며 원문 검증 완료를 뜻하지 않습니다. 회수율은 최종 판정 정확도/확률이 아닙니다.','',
      '| 방식 | 상위5 | 후순위 | 반환 범위 밖 | 입력/필터 문제 |','|---|---:|---:|---:|---:|']
    for method in ['vector','bm25','hybrid']:
        c=Counter(r['reason'] for r in rows if r['method']==method)
        lines.append(f"|{method}|{c['상위 5건 회수']}|{c['후순위 회수']}|{c['필터 통과·반환 범위 밖']}|{c['입력 문서 없음']+c['필터 제외']}|")
    lines+=['','## 질문과 근거 사례','검색 결과는 비교 참고용입니다. 현재 공고의 전체 참가자격 판정을 대체하지 않습니다.']
    for card in cards:
        if card['method']!='hybrid':continue
        lines+=['',f"### {card['query_id']}",card['query'],'']
        for r in (r for r in rows if r['query_id']==card['query_id'] and r['method']=='hybrid'):
            lines.append(f"- 정답 연결 {r['link_id']}: {r['candidate_bid_no']} / {r['rank']}위 / {r['reason']}")
        for item in card['results'][:5]:
            m=item['metadata'];lines += ['',f"**{m.get('bid_no')} · {m.get('title','')}**",item['text'],
              f"출처: {m.get('evidence_file') or m.get('source_file') or '파일 미기재'} / {m.get('evidence_location','위치 미기재')} / 차수: {m.get('bid_ord','미확인')}"]
    (out/'report.md').write_text('\n'.join(lines),encoding='utf-8')
    (out/'inputs.json').write_text(json.dumps({'documents_sha256':hashlib.sha256(args.documents.read_bytes()).hexdigest(),'run':str(args.run),'API_calls':0},indent=2),encoding='utf-8')
    print('진단 저장:',out)
if __name__=='__main__':main()
