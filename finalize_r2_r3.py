"""Verify active R2/R3 defaults, saved evaluations, provenance and upload hashes.
Without --publish this never uploads. --offline is not publish-ready validation.
"""
import argparse
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime

ROOT = Path(__file__).resolve().parent
SCRIPTS = 'apply_r3_source_review.py audit_r3_results.py build_r2_smoke_index.py build_r3_index.py build_retrieval_index.py check_r2_input.py check_r3_gold_coverage.py check_r3_input.py configure_local_data.py diagnose_r3_ranks.py evaluate_r3.py evaluate_retrieval.py export_source_review.py finalize_r2_r3.py prepare_r2_eval_inputs.py prepare_r2_expanded_data.py prepare_r2_smoke_data.py prepare_r3_data.py prepare_r3_eval.py review_r3_data.py test_r2_smoke_search.py test_r3_edge_cases.py test_r3_hybrid.py test_r3_retrieve.py test_r3_search.py complete_r2_r3_inputs.py activate_r2_r3.py'.split()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def run(command, log):
    p = subprocess.run(command, cwd=ROOT, text=True, encoding='utf-8', errors='replace',
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env=dict(os.environ, PYTHONIOENCODING='utf-8'))
    log.write_text(p.stdout, encoding='utf-8')
    print(p.stdout)
    if p.returncode:
        raise RuntimeError('실행 실패. 로그: ' + str(log))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-root', type=Path, required=True)
    ap.add_argument('--offline', action='store_true', help='BM25 동작 확인만; 게시 준비 완료로 처리하지 않음')
    ap.add_argument('--publish', action='store_true')
    args = ap.parse_args()
    if args.publish and (os.name != 'nt' or args.offline):
        raise ValueError('게시에는 Windows의 실제 기본 검색 검사가 필요합니다.')
    root = args.data_root.resolve()
    os.environ['RAG_DATA_ROOT'] = str(root)
    os.environ.setdefault('RAG_CHROMA_PATH', str(root / 'chroma'))
    from rag.retrieval_config import load_active, within_root, sha256, METHODS, CONFIG_NAME
    from rag.final_checks import evaluation_audit, verify_index, check_results, load
    config = load_active(root)
    if any(e["method"] == "hybrid_weighted" for e in config["sources"].values()):
        raise ValueError("이 도구는 이전 정답/Top5 기록용입니다. 가중 R2/R3는 check_r2_selected_default.py / check_r3_selected_default.py와 확장 평가 결과로 확인하세요.")
    if not args.offline and not os.environ.get('OPENAI_API_KEY'):
        raise ValueError('OPENAI_API_KEY 환경변수를 설정하세요. 키를 채팅이나 파일에 공개하지 마세요.')
    out = root / 'processed' / ('r2_r3_finish_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    out.mkdir()
    state = {'state': 'running', 'mode': 'offline_bm25' if args.offline else 'live_defaults',
             'publish_ready': False, 'github_uploaded': False, 'steps': []}
    write_json(out / 'status.json', state)
    try:
        print('[1/4] 공통·회귀·최종 연결 검사')
        run([sys.executable, '-m', 'pytest', 'tests/rag/common', 'tests/revision', 'tests/finalization', '-q'], out / 'tests.txt')
        run([sys.executable, 'test_r3_edge_cases.py'], out / 'edge_cases.txt')
        state['steps'].append('tests_passed')
        print('[2/4] 평가 재집계·정답 후보 포함·실제 색인 내용 확인')
        evaluations = {}
        inventories = {}
        for source in METHODS:
            entry = config['sources'][source]
            folder = within_root(root, entry['evaluation'])
            result = evaluation_audit(folder, source)
            document_path = within_root(root, entry['documents'])
            if sha256(document_path) != result['summary']['hashes']['documents']:
                raise ValueError('활성 문서와 평가 스냅샷이 다릅니다: ' + source)
            inventories[source] = verify_index(within_root(root, entry['manifest']), document_path, source)
            evaluations[source] = result
        write_json(out / 'evaluation_audit.json', {s: r['audit'] for s, r in evaluations.items()})
        write_json(out / 'active_config_snapshot.json', config)
        state['steps'].append('evaluations_and_indexes_verified')
        print('[3/4] 기본 함수 호출·출처·평가 당시 순위 확인')
        from rag.r2 import retrieve as r2
        from rag.r3 import retrieve as r3
        checks = []
        for source, fn in [('R2', r2), ('R3', r3)]:
            result = evaluations[source]
            method = 'bm25' if args.offline else METHODS[source]
            for q in result['queries']:
                filters = {'mode': 'EVALUATION', 'target_posted_at': int(q['target_posted_at']),
                           'target_business_group_id': q['target_business_group_id']}
                trace = {}
                start = time.perf_counter()
                # In live mode deliberately omit method and manifest_path: exercise integration defaults.
                kwargs = {'method': 'bm25'} if args.offline else {}
                returned = fn(q['query_text'], filters, trace=trace, **kwargs)
                evidence = check_results(returned, filters, source)
                expected_record = next(d for d in result['details'] if d['method'] == method and d['query_id'] == q['query_id'])
                expected = expected_record['results'][:5]
                if [(r['id'], r['text']) for r in returned] != [(r['id'], r['text']) for r in expected]:
                    difference_path = out / 'search_difference.json'
                    write_json(difference_path, {
                        'source': source, 'query_id': q['query_id'], 'method': method,
                        'query': q['query_text'], 'filters': filters,
                        'previous': expected, 'current': returned,
                        'previous_trace': expected_record['trace'], 'current_trace': trace,
                        'same_order': [r['id'] for r in expected] == [r['id'] for r in returned],
                        'same_members': {r['id'] for r in expected} == {r['id'] for r in returned},
                    })
                    write_json(out / 'search_checks.json', checks)
                    raise ValueError('평가 당시 Top5와 달라졌습니다. 진단 파일: ' + str(difference_path))
                if trace['collection_name'] != config['sources'][source]['collection'] or any(r['metadata']['retrieval_method'] != method for r in returned):
                    raise ValueError('기본 검색 방식/컬렉션 연결 불일치')
                checks.append({'source': source, 'query_id': q['query_id'], 'method': method,
                               'seconds': time.perf_counter() - start, 'trace': trace,
                               'results': returned, 'provenance': evidence, 'same_top5_as_evaluation': True})
            print(source, '색인', inventories[source]['count'], '질문', len(result['queries']), '출처·순위 확인 완료')
        write_json(out / 'search_checks.json', checks)
        state['steps'].append('default_searches_verified' if not args.offline else 'offline_searches_verified')
        print('[4/4] 검증 기록·외부 자료 목록·업로드 해시 작성')
        report = ['# R2·R3 제출 전 검증 결과', '', '작성일: ' + datetime.now().astimezone().isoformat(),
                  '모드: ' + state['mode'], '', '공통·회귀 테스트와 정상 0건/잘못된 필터 구분 검사를 통과했다.',
                  '아래 비교 수치는 저장된 평가를 재집계한 값이다. 이번 검색은 선택한 방식의 기본 호출 연결·Top5 유지·출처 표시를 확인했다.',
                  '', '|대상|방식|회수 연결|Recall@5|차수 일치|', '|---|---|---:|---:|---:|']
        evidence_dir = ROOT / 'docs/rag/evaluation'
        evidence_dir.mkdir(parents=True, exist_ok=True)
        all_ranks = []
        for source, result in evaluations.items():
            write_json(evidence_dir / (source.lower() + '_summary.json'), result['summary'])
            all_ranks.extend(result['ranks'])
            for method, score in result['summary']['methods'].items():
                report.append(f"|{source}|{method}|{score['matched_links']}/{score['total_links']}|{score['micro_recall_at_5']:.2%}|{score['ordinal_value_hits']}|")
        write_json(evidence_dir / 'evaluation_audit.json', {s: r['audit'] for s, r in evaluations.items()})
        write_json(evidence_dir / 'gold_rank_diagnostics.json', all_ranks)
        report += ['', f'실행 확인: {len(checks)}개 질문.',
                   '- 선택 방식: R2 vector, R3 hybrid. 가중 RRF 1:2는 채택하지 않았다.',
                   '- 실제 결과의 출처 파일·위치·차수 표시와 메타데이터 필터를 확인했다.',
                   '- 출처 표시 보완은 원문 인용 내용 전체의 사람 검수를 뜻하지 않는다.',
                   '- R2는 17건·7질문, R3는 72건·15질문의 개발 평가다. 최종 Agent 판정 정확도가 아니다.',
                   '- 연동 담당자 전달·LangGraph 실행·GitHub 업로드·다른 환경 재현은 별도 상태다.',
                   '- 테스트 수와 실행 내역은 tests.txt 및 search_checks.json을 참조한다.']
        if args.offline:
            report += ['- 이번 실행은 API 없는 BM25 확인이다. 기본 vector/hybrid 확인 및 게시 준비는 완료하지 않았다.']
        report_path = ROOT / 'docs/rag/R2_R3_제출전_검증결과.md'
        if report_path.exists():
            (out / 'report_before.md').write_bytes(report_path.read_bytes())
        report_path.write_text('\n'.join(report) + '\n', encoding='utf-8')
        (out / 'report.md').write_bytes(report_path.read_bytes())
        write_json(out / 'environment.json', {'python': sys.version, 'packages': {
            name: importlib.metadata.version(name) for name in ['pytest', 'chromadb', 'openai', 'kiwipiepy', 'rank_bm25', 'openpyxl']}})
        external = {root / 'processed' / CONFIG_NAME}
        for source, entry in config['sources'].items():
            external.update(within_root(root, entry[key]) for key in ['manifest', 'documents'])
            folder = within_root(root, entry['evaluation'])
            external.update(p for p in folder.iterdir() if p.is_file() and p.suffix in {'.json', '.csv', '.md'})
            for doc in evaluations[source]['documents']:
                meta = doc['metadata']
                relative = meta.get('ordinal_source_file') or meta.get('source_file')
                if relative:
                    checked_path = within_root(root / 'documents', relative)
                    if not checked_path.is_file():
                        raise FileNotFoundError('전달 대상 원문 없음: ' + str(checked_path))
                    expected_hash = meta.get('ordinal_source_sha256') if meta.get('ordinal_source_file') else meta.get('source_sha256')
                    if expected_hash and sha256(checked_path) != expected_hash:
                        raise ValueError('검토 이후 원문 변경: ' + relative)
                    # Keep the portable logical path even when documents is a directory link.
                    external.add(root / 'documents' / relative)
        write_json(out / 'external_data_inventory.json', {
            'sharing_location': '미기입 — 실제 팀 공유 위치를 전달 시 기록', 'chroma_included': False,
            'files': [{'path': p.relative_to(root).as_posix(), 'sha256': sha256(p)} for p in sorted(external)]})
        sheets = ROOT / '정답파일_공유'
        write_json(out / 'source_workbook_versions.json', {'files': [
            {'path': p.relative_to(ROOT).as_posix(), 'sha256': sha256(p)} for p in sorted(sheets.iterdir())
            if p.suffix.lower() in {'.xlsx', '.csv'} and not p.name.startswith('~$')]})
        files = [ROOT / p for p in SCRIPTS]
        files += [ROOT / p for p in ['rag/r2.py', 'rag/r3.py', 'rag/paths.py', 'rag/evaluation_tools.py',
                                     'rag/retrieval_config.py', 'rag/final_checks.py', 'README_R2_R3.md', 'publish_r2_r3.ps1',
                                     'docs/rag/RAG_R2_R3_설계_공통규칙_반영사항.md', 'docs/rag/R2_R3_연동_재현_안내.md',
                                     'docs/rag/R2_R3_비교결과_최종방식_20261125.md']]
        files += list((ROOT / 'rag/common').glob('*.py'))
        for folder in ['tests/rag/common', 'tests/revision', 'tests/finalization']:
            files += list((ROOT / folder).rglob('*.py'))
        files += list(evidence_dir.glob('*.json')) + [report_path, ROOT / 'r3_source_review_updates.json']
        files += [p for p in (ROOT / 'r2_r3_review_bundle').glob('*') if p.suffix in {'.json', '.csv'}]
        missing = [str(p.relative_to(ROOT)) for p in files if not p.is_file()]
        if missing:
            raise FileNotFoundError('업로드 대상 누락: ' + ', '.join(missing))
        entries = [{'path': p.relative_to(ROOT).as_posix(), 'sha256': sha256(p)} for p in sorted(set(files))]
        write_json(out / 'upload_inventory.json', {'files': entries, 'report_mode': state['mode']})
        (out / 'upload_paths.txt').write_text('\n'.join(x['path'] for x in entries) + '\n', encoding='utf-8')
        if (ROOT / '.git').exists():
            run(['git', '-c', 'core.quotePath=false', 'status', '--short'], out / 'git_status.txt')
        state.update(state='completed', publish_ready=not args.offline, output=str(out))
        write_json(out / 'status.json', state)
        print('완료:', out)
        print('게시 준비 검사:', state['publish_ready'], '/ GitHub 업로드: 미실행')
        if args.publish:
            run(['powershell', '-NoProfile', '-ExecutionPolicy', 'RemoteSigned', '-File', str(ROOT / 'publish_r2_r3.ps1'), '-ReportDir', str(out)], out / 'publish_log.txt')
            receipt = out / 'publish_receipt.json'
            if receipt.exists():
                state.update(load(receipt))
                write_json(out / 'status.json', state)
    except Exception as exc:
        state.update(state='failed', publish_ready=False, error_type=type(exc).__name__)
        write_json(out / 'status.json', state)
        print('중단. 결과 폴더:', out)
        raise


if __name__ == '__main__':
    main()
