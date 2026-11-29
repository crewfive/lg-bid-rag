"""Build a separate content-addressed collection from reviewed document JSON."""
import argparse,hashlib,json,math
from pathlib import Path
from datetime import datetime
import chromadb
from rag.common import EMBEDDING_MODEL,chroma_path,make_embedding_client,prepare_leak_metadata
from rag.paths import data_path

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--source',choices=['R2','R3'],required=True);ap.add_argument('--input',type=Path,required=True);args=ap.parse_args()
    raw=args.input.read_bytes();docs=json.loads(raw.decode('utf-8-sig'))
    if not docs or len({d['id'] for d in docs})!=len(docs):raise ValueError('문서가 비었거나 ID 중복')
    for d in docs:
        m=d['metadata']
        if not d['text'].strip() or m.get('source')!=args.source:raise ValueError('본문/출처 오류')
        if any(not isinstance(v,(str,int,float,bool)) or isinstance(v,float) and not math.isfinite(v) for v in m.values()):raise ValueError('metadata 형식 오류')
        expected=prepare_leak_metadata(m.get('posted_at') or None,m.get('known_at') or None,m.get('business_group_id'))
        if any(m.get(k)!=v for k,v in expected.items()):raise ValueError('누출 방지 metadata 불일치: '+d['id'])
        if args.source=='R2' and not (m.get('source_file') or m.get('evidence_file')):raise ValueError('R2 원문 출처 필요')
    digest=hashlib.sha256(json.dumps({'model':EMBEDDING_MODEL,'docs':docs},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    name=f'{args.source.lower()}_v2_{digest[:16]}'
    db=chromadb.PersistentClient(path=str(chroma_path(args.source)))
    c=db.get_or_create_collection(name,embedding_function=None,metadata={'embedding_model':EMBEDDING_MODEL})
    existing=set(c.get(include=[])['ids']);pending=[d for d in docs if d['id'] not in existing]
    if pending:
        client=make_embedding_client()
        for start in range(0,len(pending),16):
            batch=pending[start:start+16];response=client.embeddings.create(model=EMBEDDING_MODEL,input=[d['text'] for d in batch])
            c.upsert(ids=[d['id'] for d in batch],documents=[d['text'] for d in batch],metadatas=[d['metadata'] for d in batch],embeddings=[x.embedding for x in sorted(response.data,key=lambda x:x.index)])
    if set(c.get(include=[])['ids'])!={d['id'] for d in docs}:raise ValueError('색인 ID 불일치')
    out=data_path('processed')/f'{name}_manifest_{datetime.now().strftime("%Y%m%d_%H%M%S_%f")}.json'
    out.write_text(json.dumps({'collection_name':name,'embedding_model':EMBEDDING_MODEL,'chroma_path':str(chroma_path(args.source)),'input_path':str(args.input.resolve()),'input_sha256':hashlib.sha256(raw).hexdigest(),'document_count':len(docs)},indent=2),encoding='utf-8')
    print('새 manifest:',out,'/ 문서:',len(docs))
if __name__=='__main__':main()
