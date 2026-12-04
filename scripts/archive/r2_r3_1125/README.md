# R2·R3 11/25 방식 도구 (보관)

2026-11-25 무렵 R2·R3 색인과 평가 정답을 처음 만들 때 쓴 스크립트와 자료다. 지금 서버·그래프·테스트는 이 폴더를 부르지 않는다. 재현 기록으로만 남긴다.

- 지금 쓰는 도구: `scripts/retrieval/` (가중 hybrid 1:2 기준, `docs/rag/R2_R3_연동_재현_안내.md` 최신 절)
- 실행 결과를 보장하지 않는다. 특히 `finalize_r2_r3.py`·`publish_r2_r3.ps1`은 루트에 있던 파일 목록과 해시를 검사하도록 만들어져 있어 이 위치에서는 동작하지 않는다.
- 꼭 돌려야 하면 저장소 루트에서 `python -m scripts.archive.r2_r3_1125.<파일 이름>`으로 실행한다. 저장소 루트를 계산하는 곳은 이 위치에 맞게 고쳐 두었다(`parents[3]`).
- `r2_r3_review_bundle/r2_eval_gold.json`은 평가 정답이다. Agent 입력이나 색인에 넣지 않는다.

| 묶음 | 파일 | 하던 일 | 지금 대신하는 것 |
| --- | --- | --- | --- |
| 마무리·게시 | `finalize_r2_r3.py`, `publish_r2_r3.ps1`, `README_R2_R3.md` | 옛 선택 방식(R2 vector, R3 hybrid 1:1)의 저장 평가 재집계, 업로드 파일 해시 검사·게시 | `select_r2_default.py`, `select_r3_default.py`, `check_r2_selected_default.py`, `check_r3_selected_default.py` |
| R2 스모크 | `prepare_r2_smoke_data.py`, `build_r2_smoke_index.py`, `test_r2_smoke_search.py` | R2 17건 시험 색인 만들기·검색 | `prepare_r2_expanded_data.py`, `build_retrieval_index.py` |
| 입력 점검 | `check_r2_input.py`, `check_r3_input.py`, `check_r3_gold_coverage.py`, `review_r3_data.py`, `complete_r2_r3_inputs.py` | 정답 엑셀·입력 자료 확인, 검토된 R2 입력 준비 | `prepare_r2_expanded_data.py`, `prepare_r3_data.py` |
| 옛 R3 색인·평가 | `build_r3_index.py`, `prepare_r3_eval.py`, `evaluate_r3.py`, `diagnose_r3_ranks.py`, `audit_r3_results.py` | 옛 R3 색인, 평가 질문 준비, 순위 진단, 저장 결과 감사 | `build_retrieval_index.py`, `evaluate_r3_expanded.py`, `evaluate_retrieval.py` |
| 출처 검수 | `export_source_review.py`, `apply_r3_source_review.py`, `r3_source_review_updates.json` | 출처(차수) 누락을 사람이 검수하도록 내보내고 결과를 반영 | 검수가 끝나 지금 색인 자료에 들어가 있음 |
| R2 평가 입력 | `prepare_r2_eval_inputs.py`, `r2_r3_review_bundle/` | 승인된 R2 정답 7건과 질문 준비 | `evaluate_retrieval.py` 입력 |
| 일회성 | `configure_local_data.py`, `run_r3_search_only.py` | 옛 매니페스트 위치 옮기기, 11-30 R3 질의 4개 검색 | 없음 |
| 루트 확인 스크립트 | `test_r3_edge_cases.py`, `test_r3_hybrid.py`, `test_r3_retrieve.py`, `test_r3_search.py` | 손으로 돌리던 검색 확인. pytest 설정(`testpaths = tests`) 밖이라 테스트로 돈 적이 없다 | `tests/revision/test_retrieve.py` 등 |

함께 지운 것: `requirements-r3-eval.txt`(내용 `openpyxl==3.1.5`가 `requirements.txt`에 이미 있음).
