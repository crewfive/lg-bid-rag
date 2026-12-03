"""Relocate the two legacy manifests, preserving their original bytes."""
import json,shutil
from datetime import datetime
from pathlib import Path,PureWindowsPath
import chromadb
from rag.paths import data_path
from rag.common import chroma_path

def main():
    pending=[]
    for source,name in [('R2','r2_smoke_index_manifest.json'),('R3','r3_index_manifest.json')]:
        p=data_path('processed')/name;raw=p.read_bytes();config=json.loads(raw.decode('utf-8-sig'))
        path=chroma_path(source)
        if not (path/'chroma.sqlite3').is_file():raise ValueError('복사한 Chroma DB가 없습니다: '+str(path))
        db=chromadb.PersistentClient(path=str(path));c=db.get_collection(config['collection_name'],embedding_function=None)
        if c.count()!=config['document_count']:raise ValueError('색인 문서 수 불일치')
        config['chroma_path']=str(path)
        for field in ('input_path','input_file'):
            if field in config:
                candidate=data_path('processed')/PureWindowsPath(config[field]).name
                if not candidate.is_file():raise FileNotFoundError(candidate)
                config[field]=str(candidate)
        pending.append((p,raw,config))
    backup=data_path('processed')/('manifest_backup_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));backup.mkdir()
    for p,raw,config in pending:
        (backup/p.name).write_bytes(raw)
        p.write_text(json.dumps(config,ensure_ascii=False,indent=2),encoding='utf-8')
        print('경로 반영:',p)
    print('기존 설정 백업:',backup)
if __name__=='__main__':main()
