"""Validate local indexes, then atomically activate defaults. No API/Git call."""
import argparse
import json
import os
import shutil
from datetime import datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', type=Path, required=True)
    parser.add_argument('--r2-run', type=Path, required=True)
    parser.add_argument('--r3-run', type=Path, required=True)
    parser.add_argument('--r2-manifest', type=Path)
    parser.add_argument('--r3-manifest', type=Path)
    args = parser.parse_args()
    root = args.data_root.resolve()
    os.environ['RAG_DATA_ROOT'] = str(root)
    os.environ.setdefault('RAG_CHROMA_PATH', str(root / 'chroma'))
    from rag.retrieval_config import METHODS, CONFIG_NAME, sha256, load_active
    previous = load_active(root, required=False)
    if previous and any(e["method"] == "hybrid_weighted" for e in previous["sources"].values()):
        raise ValueError("가중 검색 활성 상태입니다. 기존 활성화 도구로 덮어쓰지 말고 python -m scripts.retrieval.select_r2_default / select_r3_default를 사용하세요.")
    from rag.final_checks import evaluation_audit, verify_index
    entries = {}
    for source in METHODS:
        run = getattr(args, source.lower() + '_run').resolve()
        run.relative_to(root)
        result = evaluation_audit(run, source)
        expected_hash = result['summary']['hashes']['manifest']
        manifest = getattr(args, source.lower() + '_manifest')
        if manifest is None:
            matches = [p for p in (root / 'processed').glob(source.lower() + '_v2*_manifest_*.json') if sha256(p) == expected_hash]
            if not matches:
                raise FileNotFoundError(source + ' 평가 당시 manifest 없음. 새 환경에서는 색인을 생성하고 --' + source.lower() + '-manifest로 지정하세요.')
            manifest = sorted(matches)[0]
        manifest = manifest.resolve()
        manifest.relative_to(root)
        documents = run / 'documents_snapshot.json'
        inventory = verify_index(manifest, documents, source)
        entries[source] = {'method': METHODS[source], 'top_k': 5, 'pool_size': 20,
                           'manifest': manifest.relative_to(root).as_posix(), 'manifest_sha256': sha256(manifest),
                           'documents': documents.relative_to(root).as_posix(), 'documents_sha256': sha256(documents),
                           'evaluation': run.relative_to(root).as_posix(), 'collection': inventory['collection']}
        print(source, '문서', inventory['count'], '기본 방식', METHODS[source], '컬렉션', inventory['collection'])
    config = {'schema_version': 1, 'activated_at': datetime.now().astimezone().isoformat(), 'sources': entries}
    target = root / 'processed' / CONFIG_NAME
    if target.exists():
        shutil.copy2(target, target.with_name(target.stem + '.backup_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.json'))
    tmp = target.with_suffix('.tmp')
    tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(target)
    print('활성 설정:', target)
    print('기존 색인·평가 결과 유지. 다음: python -m scripts.retrieval.select_r2_default / select_r3_default로 가중 방식 선택 (R2_R3_연동_재현_안내.md)')


if __name__ == '__main__':
    main()
