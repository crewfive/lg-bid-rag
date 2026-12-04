"""Merge individually reviewed source summaries. No gold reasons are read."""
import argparse,csv,hashlib,json
from pathlib import Path
from datetime import datetime
from rag.paths import data_path
from rag.common import prepare_leak_metadata
FIELDS=['bid_no','bid_ord','title','agency','posted_at','known_at','business_group_id','summary','source_file','evidence_location','review_status','known_at_basis','bid_ord_basis']


def build_reference_template(workbook_path):
    """Draft only: map notice -> business -> field Y/N. Never read result columns.

    The workbook has business-level labels, not verified ordinal-level reasons.
    Every generated record remains pending until this mapping, reason and
    historical availability are checked. Missing rows remain explicit.
    """
    from openpyxl import load_workbook
    from rag.retrieval_config import load_active_documents, sha256
    documents, digest = load_active_documents("R2")
    workbook_path = Path(workbook_path)
    workbook_hash = sha256(workbook_path)
    wb = load_workbook(workbook_path, read_only=True, data_only=True)

    def rows(sheet_name, required):
        iterator = enumerate(wb[sheet_name].iter_rows(values_only=True), start=1)
        for number, values in iterator:
            headers = [str(v).strip() if v is not None else "" for v in values]
            if required.issubset(headers):
                break
            if number >= 5:
                raise ValueError("Header not found: " + sheet_name)
        else:
            raise ValueError("Empty sheet: " + sheet_name)
        for number, values in iterator:
            yield number, dict(zip(headers, values))

    try:
        notice_business = {}
        for _, row in rows("공고별 결과", {"공고번호", "사업번호"}):
            bid = str(row.get("공고번호") or "").strip()
            business = str(row.get("사업번호") or "").strip()
            if bid and business:
                notice_business.setdefault(bid, set()).add(business)
        businesses = {}
        for number, row in rows("사업 요약", {"사업번호", "처음 공고번호"}):
            business = str(row.get("사업번호") or "").strip()
            if not business:
                continue
            if business in businesses:
                raise ValueError("Duplicate business row: " + business)
            # Explicit field prefix: winner/participation/result columns are ignored.
            labels = {k: v for k, v in row.items() if k.startswith("분야:")}
            businesses[business] = (number, labels)
        records = []
        for doc in documents:
            m = doc["metadata"]
            choices = notice_business.get(m["bid_no"], set())
            fields, mapping = [], "missing_or_ambiguous"
            if len(choices) == 1 and next(iter(choices)) in businesses:
                number, labels = businesses[next(iter(choices))]
                mapping = "business_label_draft_not_ordinal_verified"
                for name, value in labels.items():
                    value = str(value).strip().upper() if value is not None else None
                    fields.append({"name": name, "value": value if value in {"Y", "N"} else None,
                                   "reason": None,
                                   "source": {"file": workbook_path.name, "sheet": "사업 요약",
                                              "row": number, "location": name, "sha256": workbook_hash},
                                   "evidence_source": None})
            records.append({"id": doc["id"], "bid_no": m["bid_no"], "bid_ord": m["bid_ord"],
                            "review_status": "pending", "review_note": "", "known_at": None,
                            "known_at_basis": "", "mapping_status": mapping, "fields": fields})
        return {"schema_version": 1, "source": "R2", "documents_sha256": digest,
                "records": records}
    finally:
        wb.close()


def write_reference_template(workbook_path, output_path):
    store = build_reference_template(workbook_path)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never overwrite a previously reviewed file.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(store, stream, ensure_ascii=False, indent=2)
    print("R2 reference draft:", path, "/ records:", len(store["records"]))


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--additions',type=Path)
    ap.add_argument('--reference-template', action='store_true')
    ap.add_argument('--workbook', type=Path, default=Path(__file__).resolve().parents[2]/'정답파일_공유'/'기준표_2026.xlsx')
    ap.add_argument('--output', type=Path)
    args=ap.parse_args()
    if args.reference_template:
        if args.additions or args.output is None:
            ap.error('--reference-template requires --output and cannot use --additions')
        write_reference_template(args.workbook, args.output)
        return
    if args.output is not None:
        ap.error('--output is only used with --reference-template')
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