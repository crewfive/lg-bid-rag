# R2·R3 실행 안내

R2는 과거 과업 요약의 벡터 검색, R3는 자격 선례의 벡터·BM25 하이브리드 검색을 기본으로 사용한다. 반환은 id/text/score/metadata 목록, 정상 0건은 [], 오류는 공통 RetrievalError다.

- 설계·구현·실험 결과: [최종 설계 MD](docs/rag/RAG_R2_R3_설계_공통규칙_반영사항.md)
- 호출 예제·재현·전달: [연동 및 재현 안내](docs/rag/R2_R3_연동_재현_안내.md)
- 비교 수치·선택 근거: [비교 결과](docs/rag/R2_R3_비교결과_최종방식_20261125.md)
- 적용 후 검증: docs/rag/R2_R3_제출전_검증결과.md

외부 RAGData 경로는 RAG_DATA_ROOT, Chroma 경로는 RAG_CHROMA_PATH로 설정한다. OPENAI_API_KEY는 해당 PC의 환경변수에만 설정한다. API 키·가상환경·Chroma는 GitHub 업로드 대상이 아니다.

activate_r2_r3.py로 새 색인을 검증·연결한 뒤 다음을 실행한다.

```powershell
python .\finalize_r2_r3.py --data-root "C:\RAGData"
```

기본 호출·출처·평가 기록 검사이며 --publish가 없으면 업로드하지 않는다. --offline은 BM25 검사이고 기본 벡터·하이브리드 검증이나 게시 준비 완료가 아니다.

R2 17문서·7질문, R3 72문서·15질문의 개발 평가다. 검색 회수율을 Agent 최종 판정 정확도나 전체 공고 성능으로 해석하지 않는다. 기관 후보 보충·Agent 최종 선택·실제 결과 조회·LangGraph 재시도는 별도 연동 범위다.
