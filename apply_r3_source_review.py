"""확인한 원문을 별도 JSON에 적용. 원본 JSON/엑셀/정답 파일은 수정하지 않음."""
from rag.paths import data_path
import argparse
import copy
import json
from pathlib import Path


def apply(docs, patch):
    targets = set(patch['updates']) | set(patch['holds'])
    for bid in targets:
        count = sum(d.get('metadata', {}).get('bid_no') == bid for d in docs)
        if count != 1:
            raise ValueError(f'{bid}: 대상이 {count}건입니다. 입력 파일을 확인하세요.')
    reviewed, held = [], []
    for original in docs:
        d = copy.deepcopy(original)
        bid = d['metadata']['bid_no']
        if bid in patch['holds']:
            held.append({'document': d, 'reason': patch['holds'][bid]})
            continue
        if bid in patch['updates']:
            u = patch['updates'][bid]
            d.setdefault('reference', {})['source_review_previous'] = {
                'text': original['text'],
                'metadata': copy.deepcopy(original['metadata']),
            }
            d['text'] = '공고명: ' + d['metadata'].get('title', '') + '\n자격 근거: ' + u['evidence']
            for key in ('evidence_file', 'evidence_location', 'bid_ord', 'bid_ord_basis', 'content_type', 'review_note'):
                d['metadata'][key] = u[key]
            d['metadata']['evidence_verified'] = True
            d['metadata']['evidence_verification_scope'] = '기재한 원문 발췌 대조; 전체 자격판정·공개시점 검증을 의미하지 않음'
        reviewed.append(d)
    return reviewed, held


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, default=data_path('processed/r3_documents.json'))
    args = parser.parse_args()
    patch = json.loads(Path(__file__).with_name('r3_source_review_updates.json').read_text(encoding='utf-8'))
    docs = json.loads(args.input.read_text(encoding='utf-8-sig'))
    reviewed, held = apply(docs, patch)
    destinations = [(args.input.with_name('r3_documents_reviewed.json'), reviewed),
                    (args.input.with_name('r3_source_review_held.json'), held)]
    for path, data in destinations:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        print('저장:', path)
    print(f'원본 {len(docs)}건 / 원문 보완 {len(patch["updates"])}건 / 검색용 {len(reviewed)}건 / 추가 보류 {len(held)}건')
    print('원본 JSON과 기존 r3_held_rows.json은 변경하지 않았습니다.')
    print('다음 색인 입력에는 r3_documents_reviewed.json을 사용하세요.')

if __name__ == '__main__':
    main()
