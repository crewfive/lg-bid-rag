"""Pure scoring/diagnostics: gold is never passed to a retriever."""
import math
from collections import defaultdict
from rag.common import build_predicate

def weighted_rrf(rankings, weights=(1.0, 1.0), k=60):
    if len(rankings) != len(weights) or not all(math.isfinite(w) and w > 0 for w in weights):
        raise ValueError('weights must be positive finite numbers matching rankings')
    scores=defaultdict(float)
    for ranking, weight in zip(rankings, weights):
        seen=set()
        for rank, identifier in enumerate(ranking, 1):
            if identifier in seen: continue
            seen.add(identifier); scores[identifier]+=weight/(k+rank)
    return sorted(scores.items(),key=lambda x:-x[1])

def provenance(meta):
    ordinal=str(meta.get('bid_ord','')).strip()
    basis=str(meta.get('bid_ord_basis','')).strip()
    # A path prefix is displayed only as a clue, never verified evidence.
    return {'bid_ord':ordinal or '미확인',
            'bid_ord_status':'근거 기재' if ordinal and basis else '검토 필요',
            'bid_ord_basis':basis,
            'file':meta.get('evidence_file') or meta.get('source_file') or (meta.get('ordinal_source_file', '') if basis and meta.get('ordinal_source_sha256') and meta.get('ordinal_catalog_sha256') else ''),
            'location':meta.get('evidence_location',''),
            'content_type':meta.get('content_type','미기재'),
            'evidence_verified':meta.get('evidence_verified') is True}

def rank_of(results,bid,ordinal=None):
    for i,item in enumerate(results,1):
        m=item['metadata']
        if m.get('bid_no')==bid and (ordinal is None or str(m.get('bid_ord',''))==str(ordinal)):
            return i
    return None

def diagnose(link, documents, filters, results, source='R3', indexed_ids=None):
    candidates=[d for d in documents if d['metadata'].get('bid_no')==link['candidate_bid_no']]
    keep=build_predicate(filters,source=source)
    eligible=[d for d in candidates if keep(d['metadata'])]
    rank=rank_of(results,link['candidate_bid_no'])
    if not candidates: reason='입력 문서 없음'
    elif indexed_ids is not None and not any(d['id'] in indexed_ids for d in candidates): reason='색인 문서 없음'
    elif not eligible: reason='필터 제외'
    elif rank is None: reason='필터 통과·반환 범위 밖'
    elif rank<=5: reason='상위 5건 회수'
    else: reason='후순위 회수'
    return {'link_id':link['link_id'],'candidate_bid_no':link['candidate_bid_no'],
        'rank':rank,'reason':reason,'input_count':len(candidates),'eligible_count':len(eligible),
        'ordinal_rank':rank_of(results,link['candidate_bid_no'],link.get('candidate_bid_ord')),
        'candidate_checks':[{'id':d['id'],'filter_pass':keep(d['metadata']),
             'metadata':d['metadata'],'provenance':provenance(d['metadata'])} for d in candidates]}

def legacy_title_candidates(documents,filters,title,agency,bid_no):
    """5주차 select_candidates 점수/정렬 재현 + 현재 공통 필터.
    후보 데이터 범위는 현재 평가 코퍼스이며 과거 전체 운영과 동일하지 않다.
    """
    import re
    word=re.compile(r'[가-힣A-Za-z0-9]{2,}')
    stop={'2026년','2025년','구축','사업','용역','수립','위한','통한','및'}
    terms=set(word.findall(title))-stop
    keep=build_predicate(filters,source='R2');scored=[]
    for d in documents:
        m=d['metadata']
        if not keep(m) or m.get('bid_no')==bid_no:continue
        score=(3 if agency and m.get('agency')==agency else 0)+len(terms & set(word.findall(m.get('title',''))))
        if score:scored.append((score,d))
    scored.sort(key=lambda p:(-p[0],p[1]['metadata']['posted_at']))
    return [dict(d,score=float(s)) for s,d in scored[:20]]
