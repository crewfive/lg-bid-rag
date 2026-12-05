# LangGraph 설계 및 R1~R3 연동 사항

> 작성: 홍수현 (LangGraph 담당) 
> 기준: 공유 문서 13주차 탭 7.0~7.4, `docs/rag/`의 R1·R2·R3 설계  
> 성격: 팀 연동 설계와 현재 구현·검증 범위의 구분
> 현행화: 2026-12-02, `langgraph-main-integration` `8e5b624` (구현 코드 커밋·Push 완료; Workflow 테스트 196개 통과)

## 1. 한 줄 요약

설계상 LangGraph는 **현재 공고의 R1 근거 → R3 자격 선례 → 자격 판정·검증 → RFP 분석 → R2 유사 공고 → 적합도 분석**을 연결합니다. 자격 결과, 검색 장애, 근거 검증 실패, 담당자 결정에 따라 다음 단계를 바꾸고 그 이유를 State에 기록합니다. 현재 그래프에 연결된 범위는 아래에서 별도로 밝힙니다.

현재 `build_graph(deps)`는 문서 준비 → R1 자격 검색 → R3 선례 검색 → 기존 자격 Agent·검증 → R1 RFP 검색 → 기존 RFP Agent → R2 질의·후보 검색 → 기존 매칭·독립 개찰 조회 → R2 분야 참고 조회 → 기존 최종 적합도 Agent까지 연결합니다. 자격 미충족과 담당자 확인 필요 분기는 R2에 진입하지 않고 종료합니다. `entry_stage`와 `build_initial_state()`로 HITL 1 계속 진행 및 자격·RFP·적합도 단계별 재진입의 초기 State를 구성할 수 있습니다. 서버(`AgentService`)는 12-03부터 이 그래프로 분석·담당자 재개·재분석을 실행하고 `to_review_state()` → 기존 `_result()`로 응답·저장합니다(`LangGraph_서버_연동_가이드.md` 6-1). 아래는 **구현된 함수 / 그래프·Agent·API 연결 / 실제 검증**을 구분합니다.

## 2. 전체 흐름 (13주차 7.2)

| 순서 | 단계 | 입력·출력 및 연결 |
|---:|---|---|
| 1 | 첨부 문서 파싱 | 분석 대상 공고번호·차수의 첨부와 파싱 상태 확보 |
| 2 | R1 자격 근거 검색 | 현재 공고의 참가자격 원문을 자격 판정에 전달. 이전 공고 RFP 연결은 서버의 `resolve_document` 경로에 있으며 LangGraph 노드의 별도 책임은 아님 |
| 3 | R3 자격 선례 검색 | 현재 자격 문장과 관련된 과거 선례를 참고 자료로 전달. 현재 원문 근거를 대체하지 않음 |
| 4 | 자격 판정·검증 | 조건 행별 인용·근거 검증, 실패 행 1회 재작업, 가드 반영 후 `Eligibility.overall` 확정 |
| 5 | RFP 분석 및 R1 RFP 검색 | 현재 사업의 과업·범위·분야를 정리해 R2 질의에 제공 |
| 6 | R2 질의·후보 검색 | `RfpSummary.scope.text`만 질의로 사용하고 기관은 별도 `agency` 인자로 전달. 유효한 과업 정보가 없으면 검색을 `NOT_RUN`으로 생략. 그 외에는 기존 `retrieve_candidates()`가 의미 검색과 동일 기관 후보를 공통 필터 아래 결합 |
| 7 | 독립 개찰 조회·R2 최종 매칭 | 기존 `match_candidates()`가 게시일 이전 개찰 결과를 별도 조회하고 R2 후보를 매칭 Agent에 전달. 후보 행이 없으면 매칭 Agent만 생략 |
| 8 | R2 선정 공고의 적합도 참고 조회 | `Matching.selected_ids`와 `candidate_ids`를 전달. 선정 공고가 없으면 `NOT_RUN` |
| 9 | 최종 적합도 분석 | 기존 `review_fitness()`가 독립 개찰 조회 결과로 통계를 집계하고, 사용 가능한 R2 참고 정보를 전달. `Fitness`와 질문을 State에 저장 |
| 10 | 최종 응답·저장 | 기존 `_result()` 조립 규칙을 재사용할 변환부는 준비. 서버 실행 경로·응답 반환·저장은 미연결 |

## 3. State에 필요한 정보

| 구분 | 저장 내용 |
|---|---|
| 요청·모드 | `bid_no`, `bid_ord`, 대상 `posted_at`, `business_group_id`, `mode`(`EVALUATION`/`OPERATION`) |
| 문서·검색 | 파싱 상태, R1 원문 근거, R3 선례, R2 질의·후보·최종 선정·분야 참고, 각 검색의 성공·정상 0건·실패·미실행. R2 두 검색 경로의 부분 실패는 현재 전체 실패로 처리 |
| 오류·횟수 | 검색별 `RetrievalError` 정보와 1회 재시도 횟수, R1 기존 방식 대체 기록, **별도의** 자격 조건 행별 재작업 횟수 |
| 판단·후속 자료 | 검증된 `Eligibility`, RFP 요약, `Matching`, 선정 공고의 분야 참고 정보, 기존 개찰 조회 여부 `bid_result_queried`, `Fitness`와 질문 |
| 반환 연결 | 기존 `Stage`에 대응하는 `stage`, 전체 실행 실패용 `error`·`FAILED`, 종료 상태와 `to_review_state()` 변환. 검색 실패는 별도 `retrieval_status`에 보존 |
| 담당자 | 기존 `Eligibility.waiting_reason`, `conditions[]`의 `verdict`·`doc_text`, 내부 처리에 필요한 신호 코드, 담당자 결정·사유 및 실행 상태. 응답의 `signal_code`는 제외 필드이며 Agent 내부의 `signal_codes`와 구분 |

이 표는 현재 State와 남은 반환 경계를 함께 나타냅니다. `entry_stage`는 `ELIGIBILITY`(기본), `RFP_ANALYSIS`, `FITNESS` 중 하나입니다. 검색 단계 상태 `RetrievalStepStatus`에는 미실행 사유 등에 쓰는 선택적 `reason` 필드가 있으며, 기존 `error`는 검색 오류, `fallback`은 실제 대체 처리 기록의 의미를 유지합니다. `retrieval_status`와 `Matching`은 내부 State에 있으며 기존 `AnalysisResult`의 필드가 아닙니다. 기존 `Eligibility` 등의 응답 계약은 변경하지 않았습니다.

## 4. R1~R3 공통 검색 계약과 그래프 책임

R2·R3 검색 계약은 `retrieve(query, filters, top_k) -> [{id, text, score, metadata}]`이며, R1은 공고번호·차수에 묶인 `qualification_evidence(bid_no, bid_ord, filters, *, docs=None)`와 `rfp_context(bid_no, bid_ord, filters, *, docs)` 등을 사용합니다. 현재 그래프 노드는 두 함수에 이번 분석의 `documents`를 전달합니다. R1 검색 본체는 그중 읽기에 성공한 문서의 `file_id`로 검색 범위를 제한해 기존 색인에 남은 다른 파일이 섞이지 않게 합니다. `filters`는 `mode`, 정수 YYYYMMDD인 `target_posted_at`을 받으며, `target_business_group_id`는 R2·R3 평가 모드에서 필수이고 운영 모드에서는 생략할 수 있습니다. R1은 평가 모드에서도 사업 그룹을 필수로 요구하지 않습니다. 공용 `rag/common/`에는 `RetrievalError`, `validate_filters`, `build_where`, `build_predicate` 등이 구현돼 있습니다.

### 현재 `rag.common`에서 export되는 이름

| 용도 | 현재 소스에서 확인한 함수·클래스 | LangGraph 연결 시 사용처 |
|---|---|---|
| 날짜·메타데이터 | `to_yyyymmdd`, `prepare_leak_metadata`, `date_unverified` | 날짜 정규화와 누출 방지 메타데이터, 운영 모드의 날짜 미확인 표시 |
| 필터 | `validate_filters`, `build_where`, `build_predicate` | 검색 입력 검증과 벡터·BM25 조회 전 후보 필터 |
| 오류 | `RetrievalError`, `from_exception`, `RetrievalError.to_state()` | 검색 오류 분류, State 직렬화, 검색별 재시도 판단 |
| 검색 공통 도구 | `chroma_path`, `make_embedding_client`, `rrf` | R별 retriever에서 저장 경로·임베딩 클라이언트·검색 순위 결합 |
| 파일 형식 | `detect_format` | 첨부 형식 판별. 본문 파서가 아님 |

위 공용 모듈과 R별 검색 함수는 현재 소스에 구현돼 있습니다. R2 선정 공고의 분야 참고 정보는 `rag.r2.get_suitability_references()`가 담당하며, `workflow/r2_node.py`의 노드를 통해 `build_graph(deps)`에 연결됐습니다. 참고 JSON 경로는 `build_graph(..., r2_reference_path=...)`로 주입하며 특정 PC 경로나 자료 파일명을 고정하지 않습니다. 선정 공고가 있는데 경로가 없으면 참고 조회를 `FAILED`로 기록하고 적합도 분석을 계속합니다.


| 경우 | LangGraph 처리 |
|---|---|
| 결과 있음 | R별 결과·출처를 State에 저장하고 후속 Agent에 전달 |
| 정상 0건 | R1 자격은 `[]`·`EMPTY`, R1 RFP는 `""`·`EMPTY`. 다른 검색은 각 반환 계약의 빈 결과를 사용하며 검색 장애와 구분해 진행 |
| 검색 실패 | `RetrievalError(source, reason, message, cause)`를 받음. `retryable=True`일 때 **해당 검색만 1회** 재시도 |
| 최종 실패 | 오류의 `source`, `reason`, `retryable`, `message`, 문자열화한 `cause`와 사유·대체 경로를 기록 |

공용 `make_embedding_client()`는 OpenAI 클라이언트를 `max_retries=0`으로 생성합니다. 그래프에 연결된 R1·R2·R3 노드는 `retryable=True`인 검색 오류만 해당 호출에 한해 한 번 재시도합니다. `RetrievalError.to_state()`는 원인 예외의 `cause`를 문자열로 저장합니다. 평가 모드는 `known_at < 대상 posted_at`과 동일 사업 그룹 제외, 운영 모드는 날짜 조건을 적용합니다. 기존 RAG 설계는 과거 공고 재분석에 평가 모드를 사용하도록 정합니다. 현재 LangGraph의 단계별 재분석은 전달된 `AnalyzeRequest.mode`를 사용하며, 현행 서비스 계약에서 재분석 시 평가 모드로 자동 전환하는 동작은 확인되지 않습니다. RAG 설계의 과거 공고 재분석과 서비스의 단계별 재분석 간 적용 범위는 추가 확인이 필요합니다. 운영 모드의 날짜 미확인 자료를 쓰면 그 사실을 표시합니다.

### R별 0건·최종 실패 경로

| 검색 | 정상 0건 | 최종 실패 |
|---|---|---|
| R1 자격·RFP | 자격 `[]`·`EMPTY`, RFP `""`·`EMPTY`를 Agent에 전달. 빈 결과 자체는 대체 사유가 아님 | 결과 `None`·`FALLBACK`으로 두고 자격은 기존 키워드 상위 8쪽, RFP는 원본 문서 텍스트 최대 40,000자로 대체. 인용 검증·가드 유지 |
| R2 후보 | `r2_candidates=[]`·`EMPTY`. 기존 독립 개찰 조회는 실행하고 매칭 Agent만 생략 | `r2_candidates=[]`·`FAILED`와 오류 기록. 기존 독립 개찰 조회는 실행하고 매칭 Agent만 생략. 두 경우 모두 적합도 분석 진행 |
| R2 분야 참고 | 선정 공고가 있으면 `[]`·`EMPTY`, 없으면 `[]`·`NOT_RUN`. 적합도 분석 진행 | `[]`·`FAILED`와 오류 기록. 참고 없이 적합도 분석 진행 |
| R3 | 검색 결과가 없는 `EMPTY`는 정상 0건으로 기록하고 빈 리스트(`[]`)를 자격 판정 Agent에 전달 | `FAILED`는 기존 오류 정보로 기록하고 빈 리스트(`[]`)를 전달. 질의를 만들 수 없는 `NOT_RUN`도 빈 리스트(`[]`)를 전달. 기존 과거 사례 fallback은 적용하지 않음 |

`bd7e8ec`의 R1 노드는 색인 최종 실패 시 자격·RFP 검색을 모두 건너뛰고, 자격 검색과 RFP 검색이 각각 최종 실패했을 때도 원본 Agent 입력으로 진행합니다. `RetrievalError.retryable=True`일 때 해당 색인 또는 검색 호출만 한 번 재시도하며, 실패 이유는 `error=RetrievalError.to_state()`와 `"R1 검색 실패, 기존 방식 사용"` WARNING 로그에 남깁니다. 색인 성공 여부는 `r1_index`에 별도로 기록합니다.

| 실패 위치 | State 저장값 | 이후 경로와 대체 기록 |
|---|---|---|
| R1 색인 최종 실패 | `r1_index`: `FAILED`, 색인 시도 1~2회와 색인 오류. `r1_qualification_pages=None`, `r1_qualification`: `FALLBACK`, `attempts=0`, 같은 오류 | 자격 검색은 호출하지 않고 기존 `find_qualification_pages(docs)` 사용. 자격 판정이 `ELIGIBLE`로 RFP 단계까지 가면 RFP 검색도 호출하지 않으며 `r1_rfp_text=None`, `r1_rfp`: `FALLBACK`, `attempts=0`, 같은 오류를 기록하고 기존 `documents_text` 사용. RFP 단계에 가지 않으면 `r1_rfp`는 없음 |
| R1 자격 검색 최종 실패 | `r1_index`: `FOUND`, `r1_qualification_pages=None`, `r1_qualification`: `FALLBACK`, 검색 시도 1~2회와 검색 오류 | 기존 `find_qualification_pages(docs)` 사용. R1 근거가 없어 R3 선례 검색은 `NOT_RUN` → **자격 판정은 선례 없이 진행**(빈 목록, 자격확인 시트 사례로 대체하지 않음) |
| R1 RFP 검색 최종 실패 | 기존 색인·자격 상태 보존, `r1_rfp_text=None`, `r1_rfp`: `FALLBACK`, 검색 시도 1~2회와 RFP 검색 오류 | 기존 `documents_text` 사용 |

각 노드는 실패 결과를 반환할 때 `fallback=None`으로 두고, 그래프의 Agent 단계가 원본 입력을 **실제로 선택할 때** 자격은 `original_qualification_pages_selected`, RFP는 `original_documents_text_selected`를 기록합니다. `None`이면 해당 Agent 인자를 넘기지 않아 원본 함수를 사용하고, 정상 0건의 `[]`·`""`는 그대로 넘깁니다. RFP 노드는 원본 Requirements Agent와 같이 제안요청서(`RFP`)를 먼저 놓도록 `docs`를 안정 정렬해 `rfp_context`에 전달하며 State의 문서 순서는 바꾸지 않습니다.

R1 자격·RFP **노드**는 고정된 질의로 검색하므로 정상 0건을 `EMPTY`로 기록하고 빈 결과를 Agent에 전달합니다. Agent의 **별도 문서 검색 도구**는 LLM이 자유롭게 질의를 생성하므로 R1 검색이 정상 0건이면 재시도 없이 기존 키워드 검색으로 대체합니다(`agent/tools/search_tool.py`). 은서님 PR 리뷰에서 구분한 의도된 정책 차이이며 두 기존 구현을 유지합니다.

PR #9를 `2c2f841`에서 병합한 후, 기존 R2 `retrieve_candidates()`는 의미 검색과 동일 기관 조회를 한 호출에서 결합하는 계약을 유지합니다. 어느 한쪽이 `RetrievalError`로 실패해도 노드는 전체 `FAILED`로 처리하며 부분 결과 사용 정책은 구현하지 않았습니다. 그래프는 기존 `search_r2_candidates()`의 `top_k=5` 호출과 RAG 본체의 `agency_limit=5`, `pool_size=20` 기본값을 유지합니다. 활성 `hybrid_weighted` 설정의 vector:BM25 1:2를 RAG 본체가 적용하며 그래프가 별도 가중치를 지정하지 않습니다. 활성 설정이 없는 경우도 1:2가 기본이고, 레거시 R2 `vector` 활성 설정은 그대로 따릅니다. 106건 자료의 실제 검색·분야 참고 조회는 아직 통합 검증하지 않았습니다.

`3092990`에서 확정된 R2 질의는 `RfpSummary.scope.text`의 공백만 정규화한 문자열입니다. 공고명·분야를 추가하지 않고, 기관은 기존 `agency` 인자로 넘깁니다. 과업 내용이 공백 또는 `기재 없음`이면 공고명으로 대체하지 않고 R2 후보 검색을 호출하지 않습니다. `r2_query=""`, `r2_candidates=[]`, `retrieval_status.r2_candidates`에 `NOT_RUN`·`attempts=0`·`reason=no_usable_task_scope`를 기록합니다. 이 경우에도 기존 `match_candidates()`의 독립 개찰 조회와 적합도 분석을 이어갑니다. 날짜·동일 사업군 누출 방지 필터는 유지합니다.

협의 근거: 2026-12-02 별도 전달된 PR #8 댓글 원문에서 정연님(`cjy08044-tech`)이 R2 질의 (1)번을 확정하며 `scope.text` 단독 사용, 과업 정보 부족 시 대체 검색 없이 `NOT_RUN`, 별도 `agency`·누출 방지 필터·가중 hybrid 1:2 유지를 명시했습니다. 전달된 발췌에는 정확한 게시 시각이 없어 기록하지 않습니다. 위의 `기재 없음` 판정과 `no_usable_task_scope` 값은 이를 적용한 LangGraph 코드의 구현 내용입니다.

현재 R3는 R1 자격 문장을 Q2~Q6별로 묶고 조건당 상위 5건을 검색합니다. `text-embedding-3-small`의 `cl100k_base` 토큰 수가 8,191 이하이면 조건당 한 번만 검색합니다. 초과하면 원문 순서를 유지하며 페이지 경계부터 나누고, 단일 페이지가 초과하면 유니코드 문자 경계에서 추가 분할합니다. 분할 질의를 순서대로 이어 붙이면 기존 질의와 정확히 같습니다. 토크나이저는 공식 `tiktoken.encoding_for_model`로 초기화합니다. 첫 실행에는 `tiktoken` 캐시 상태에 따라 공식 데이터 다운로드가 필요할 수 있습니다.

분할 검색 결과는 조건 내부에서 ID 중복을 제거하고 공통 RRF 순위로 통합해 조건당 최대 5건으로 만듭니다. 분할되지 않은 조건은 기존 검색 순서를 그대로 사용합니다. 그런 다음 Q2~Q6의 결과를 기존 순위·조건 순서대로 교차 병합해 **최종 선례 최대 5건**을 Agent에 전달합니다. 각 분할 질의의 토큰 수·시도 횟수·오류는 `r3_query_status`, 조건별 집계는 `r3_condition_status`에 기록합니다. 일부 분할이 실패해도 확보한 결과는 사용하며 실패 기록은 보존합니다.

정연님 답변에 따라 R3 `FOUND`는 검색된 선례를 자격 판정 Agent에 전달하고, `EMPTY`·`FAILED`·`NOT_RUN`은 빈 리스트(`[]`)를 전달합니다. 기존 과거 사례 fallback은 적용하지 않으며, 선례 없이 현재 공고 원문과 기존 자격 판단·근거 검증 절차를 유지합니다. **즉 R3 미실행·실패 시 자격 판정은 선례 없이 한다**(`graph.py` `_eligibility`: R3 상태가 있으면 `r3_hits`(없으면 `[]`), 자격확인 시트 사례(`pick_cases`)는 R3 노드를 아예 거치지 않는 직접 호출에서만 쓰임). `NOT_RUN`은 검색을 호출하지 않고 `attempts=0`, `r3_hits=[]`로 기록합니다. 이때 선택적 `reason`은 R1 색인 `FAILED`이면 `r1_index_failed`, R1 자격 검색 `FALLBACK`이면 `r1_qualification_failed`, R1 자격 검색 `EMPTY`이면 `r1_qualification_empty`, 그 밖에 사용 가능한 Q2~Q6 질의를 만들 수 없으면 `no_usable_r3_query`입니다. `EMPTY`와 `FAILED`에는 같은 사유를 `reason`에 중복 기록하지 않고 정상 0건 상태와 기존 오류 정보로 구분합니다.

R2 **검색 후보는 있었으나 최종 매칭 결과가 0건**인 경우에는 검색 `FOUND`와 비어 있는 `Matching.draft.similar`를 각각 보존해 후보 검색 0건과 구분합니다. 검색 `EMPTY`·`FAILED` 및 최종 매칭 없음 모두 기존 `match_candidates()`의 독립 개찰 조회를 유지합니다. 최종 선정 공고가 없으면 분야 참고 조회만 `NOT_RUN`으로 생략하고, 기존 `review_fitness()`가 개찰 결과로 통계를 집계해 적합도 분석을 계속합니다. 개찰 조회 결과가 실제 0건이어도 `bid_result_queried=True`입니다.

## 5. 자격 근거 검증·담당자 분기

인용 대조(`check_quote`), 근거 검증 Agent, 가드와 조건 행 재작업은 자격 서브그래프(`agent/flow/flow.py`의 `eligibility_graph`)에 있습니다. `build_graph(deps)`의 `eligibility` 노드가 이 서브그래프를 부르고 최종 `Eligibility.overall`로 분기합니다(이슈 #21. 이전에는 `judge_eligibility` 함수 안의 반복문). `build_graph()`를 deps 없이 호출하는 경로는 호출자가 검증된 Eligibility를 입력했다고 가정하고 분기만 수행합니다. 검색 재시도 횟수와 조건 행 재작업 횟수는 별개입니다.

| 최종 결과 | 다음 단계 |
|---|---|
| `ELIGIBLE` | 5번 RFP 분석 |
| `INELIGIBLE` | 사유 저장 후 `EARLY_EXIT` |
| `NEEDS_CHECK` | 확인 사유 저장 후 `WAITING_HUMAN` |

현재 분기 코드에서는 `INELIGIBLE`이면 `early_exit_reason`만, `NEEDS_CHECK`이면 `waiting_reason`만 내부 State의 `reason_summary`에 기록합니다. 값이 없으면 다른 분기의 사유를 대신 사용하지 않습니다. `to_review_state()`는 사유가 담긴 `Eligibility`를 기존 `ReviewState`로 변환하며, 기존 서비스의 실제 `AnalysisResult` 조립·저장 호출과 담당자 재개는 아직 연결되지 않았습니다.

담당자 확인 결정값과 최종 결정 API의 의미는 기존 API·스키마 계약을 따릅니다. 관련 API와 `GraphBidReviewAgent.resume()`는 이 저장소에 있으나 현재 서비스는 LangGraph를 호출하지 않습니다. `waiting_human`은 `WAITING_HUMAN` 종료 State를 만들며, 기존 저장 결과를 이용해 **새 State로 다시 진입**하는 방식의 연결부가 준비됐습니다. interrupt·checkpointer는 도입하지 않았습니다. 담당자 판정 반영·메모 구성은 기존 `_apply_human_review()`·`_human_notes()`를 서비스에서 재사용합니다. `exclude`는 즉시 `EARLY_EXIT`, `hold`는 기존 API의 `WAITING_HUMAN` 유지를 따르므로 그래프 재실행이 없습니다. 기존 서비스의 HITL 2 최종 결정 처리는 이번 HITL 1 재개·단계별 재분석 진입 구조와 별개이며 변경하지 않습니다. 역할 분담은 수현님이 그래프 내부 HITL 분기·재개·단계별 재진입 구조, 유진님이 기존 Agent 서비스 실행 경로 전환·서버 API 연동을 맡습니다.

### 단계별 진입 라우팅과 초기 State (`abf4803`, `8e5b624`)

`build_initial_state(request, entry_stage, previous_result, eligibility, human_notes)`는 실행 목적별 **새로운** `WorkflowState`를 만듭니다. 기본 `ELIGIBILITY`는 이전 결과를 쓰지 않습니다. HITL 1 계속 진행은 서비스에서 담당자 판정을 반영한 `Eligibility`와 메모를 명시적으로 넘겨 `RFP_ANALYSIS`에 진입합니다. RFP 재분석은 이전 `Eligibility`만, FITNESS 재분석은 이전 `Eligibility`와 `RfpSummary`를 사용합니다. 후속 진입은 기존 `AgentService.reanalyze()`와 같이 `overall=ELIGIBLE` 또는 `unconfirmed=True`를 허용하며 FITNESS에는 유효한 RFP 요약이 필요합니다. 이전 문서·검색 상태·검색 결과·질문·후속 분석 결과는 새 State에 복사하지 않습니다.

문서 준비 후 `_route_entry()` Conditional Edge가 경로를 고릅니다. `ELIGIBILITY`는 기존 R1 자격 → R3 → 자격 Agent의 전체 경로, `RFP_ANALYSIS`는 R1 자격·R3·자격 Agent를 건너뛰고 **R1 RFP 색인 준비** → R1 RFP 검색 → RFP Agent, `FITNESS`는 자격·RFP 분석을 건너뛰고 R2 후보 검색부터 진행합니다. RFP 재진입 색인이 최종 실패하면 R1 RFP 검색을 호출하지 않고 원본 문서 텍스트를 기존 RFP Agent 입력으로 선택합니다. 모든 경로는 문서를 새로 준비합니다. 별도 실행 진입 함수 없이 기존 `build_graph(deps, reference_path=..., r2_reference_path=...).invoke(state)`를 사용합니다. 상세 시그니처와 서비스 호출 예시는 [서버 연동 가이드](LangGraph_서버_연동_가이드.md)에서 관리합니다.

`contracts.schemas.Status`는 실행 상태, `Eligibility.overall`은 자격 결과를 뜻하며 두 타입 모두 이 저장소에 정의돼 있습니다.

### 기존 결과 반환 계약과의 연결 준비

`WorkflowState`는 `stage`, `status`(`FAILED` 포함), 전체 실행 오류용 `error: AgentError | None`, 독립 개찰 조회 여부 `bid_result_queried`를 가집니다. RAG 검색의 `FAILED`·`FALLBACK`은 `retrieval_status`에 별도로 기록하며, 검색 실패 후 Agent가 끝까지 실행되면 전체 상태는 `DONE`일 수 있습니다. `to_review_state(state) -> ReviewState`는 요청·문서·검증된 `Eligibility`·사람 메모·RFP 요약·`Fitness`·질문과 번호·종료 상태·개찰 조회 여부를 기존 모델에 맞게 변환합니다. 조기 종료와 담당자 확인 사유는 `Eligibility`에 보존됩니다. 초기 단계의 전체 실행 실패라 아직 없는 문서·자격 결과는 비어 있는 기존 `ReviewState` 값으로 두며, 정상 종료에는 문서·자격 결과를 요구합니다.

기존 `AgentService._result(request_id, review_state, started, error)`에 변환 결과를 전달해 `EARLY_EXIT`, `WAITING_HUMAN`, `DONE`, `FAILED` 응답을 만드는 호환성은 fixture 테스트로 확인했습니다. 기존 최종 의견·점수·`FitSummary`·사유 조립 규칙을 중복 구현하지 않았습니다. **실제 서비스 실행 경로에서 이 변환과 `_result()` 호출은 아직 연결되지 않았습니다.** `error`는 `ReviewState`의 필드가 아니므로 전체 실행 실패 시 별도 `AgentError` 인자로 전달해야 합니다.

노드가 정상 반환하면 `_at_stage`가 `stage`를 State에 기록합니다. 노드 도중 예외가 나면 그 노드의 반환 State는 없으므로 `WorkflowNodeError(stage, cause)`로 실행 단계와 원래 예외를 호출자에게 전달합니다. 실제 `graph.invoke()` 예외 경로도 테스트했습니다. 기존 서비스의 `_error_for()`·`_result()`가 만드는 `FAILED` 응답 정책을 먼저 확인해 연결하고, 부분 State 보존이 필요한지는 그 뒤 협의합니다. 현재 `AnalysisResult`에는 `retrieval_status`가 없으므로 R2 후보 검색 `EMPTY`·`FAILED`·`NOT_RUN`과 최종 매칭 0건을 응답 객체만으로 구분할 수 없습니다. 내부 State의 검색 상태를 어떻게 저장·노출할지는 서버 담당자와 확인해야 합니다.

## 6. 현재 소스와 남은 연동

| 구분 | 현재 상태 |
|---|---|
| 검색 본체·독립 노드 | 최신 main의 R1 색인·검색 본체와 R2·R3 검색 본체 유지. R1 자격·RFP 노드는 `bd7e8ec`에서 현재 문서 전달, 색인 실패 후 검색 생략, RFP 우선 정렬, 실패 State·로그를 반영. R3 선례, R2 후보·분야 참고의 독립 노드와 상태·재시도 처리 유지. R3는 `NOT_RUN` 사유 기록을 보완 |
| 실제 `build_graph(deps)` 연결 | 문서 준비 → R1 자격 → R3 선례 → 기존 자격 Agent·검증. R3는 Q2~Q6 조건별 질의·토큰 분할 후 최종 최대 5건을 전달. `ELIGIBLE`이면 R1 RFP 검색 → 기존 RFP Agent → R2 질의·후보 검색 → 기존 매칭·독립 개찰 조회 → R2 분야 참고 조회 → 기존 적합도 Agent. `INELIGIBLE`·`NEEDS_CHECK`는 각각 조기 종료·담당자 대기 |
| `build_graph()` 분기 전용 경로 | deps 없이 호출하면 입력된 Eligibility로 세 결과 경로를 선택. Agent·검색은 실행하지 않음 |
| R2·반환 연결 준비 | R2 후보·매칭·독립 개찰 조회·분야 참고·최종 적합도 Agent까지 그래프에 연결. `WorkflowState`에 `stage`·`error`·`bid_result_queried`·`FAILED`를 추가하고 `to_review_state()`로 기존 `ReviewState` 변환. `WorkflowNodeError`로 예외 단계·원인 전달. `_result()` 호환성은 테스트했지만 서버 호출은 미연결 |
| 서버 API·담당자 재개 | API 및 기존 Agent 재개 코드는 이 저장소에 존재. `build_initial_state()`와 `entry_stage` 라우팅은 구현됐으나 `service._run`은 현재 `BidReviewFlow.kickoff`를 실행한다. LangGraph 실행 경로 전환·최종 응답 저장 연결은 미완료. 수현님은 그래프 내부 구조, 유진님은 기존 서비스 실행 전환·서버 API 연동 담당. interrupt·checkpointer는 도입하지 않음 |
| 이전 실제 API·데이터 검증 | 앞선 검증에서 R1 테스트 공고 `fx_kosaf_ismp`의 실제 색인 10건, 검색 `FOUND`·1회·근거 9쪽, 실패 시 `FALLBACK`·`None`을 확인. R1 결과로 만든 R3 Q2~Q6 질의는 각 587·587·622·357·566토큰으로 확인. 토큰 한도 검증용 합성 질의 8,208토큰을 실제 분할 함수로 8,190·19토큰의 두 조각으로 나눴고, 원문 보존과 8,191토큰 상한 준수, 각 조각의 실제 OpenAI 임베딩 성공(`embedding_ok=True`, API 측정 8,190·19토큰)을 확인. 이번 `bd7e8ec` 회귀 테스트에서 API를 재호출한 결과는 아니며, 기존 오류 공고를 그대로 재현한 검증도 아님 |
| 이전 Mock 회귀 테스트 보고 | 가짜 검색기·runner를 사용한 관련 회귀 테스트 145개 통과로 보고됨. 당시의 정확한 실행 명령과 테스트 범위는 현재 확인되지 않음 |
| 2026-12-01 커밋 직전 재검증 | `tests/rag/workflow` 120개 통과, 실패 0개. 실행 명령: `.\.venv\Scripts\python.exe -m pytest tests/rag/workflow -q --disable-warnings --tb=short`. `pytest-asyncio` 설정 관련 경고 1종 확인 |
| `bd7e8ec` 모의 회귀 검증 (2026-12-01) | `tests/rag/workflow` **128개 통과**, `tests/agent/agents/test_r1_optional_args.py` **13개 통과**, 실패 0개. 명령: `.\.venv\Scripts\python.exe -m pytest tests/rag/workflow -q --disable-warnings --tb=short` 및 `.\.venv\Scripts\python.exe -m pytest tests/agent/agents/test_r1_optional_args.py -q --disable-warnings --tb=short`. 가짜 임베딩·Agent runner·R3와 임시 Chroma를 사용한 검증이며 실제 OpenAI API를 호출하지 않음. 두 실행에서 `pytest-asyncio`의 fixture loop scope 미설정 경고 1종이 출력됨. `--disable-warnings`를 사용해 전체 경고 건수는 집계하지 않음 |
| 현재 모의·fixture 검증 (2026-12-01) | `tests/rag/workflow` **159개**, `tests/agent/test_service.py tests/agent/agents/test_r1_optional_args.py tests/agent/flow/test_guards.py` **102개** 통과. PowerShell에서 `$env:LOCALAPPDATA=(Resolve-Path '.venv/test-localappdata').Path; $env:CREWAI_STORAGE_DIR=(Resolve-Path '.venv/test-crewai').Path`를 지정한 뒤 `.\.venv\Scripts\python.exe -m pytest -q --tb=short tests/rag/workflow` 및 `.\.venv\Scripts\python.exe -m pytest -q --tb=short tests/agent/test_service.py tests/agent/agents/test_r1_optional_args.py tests/agent/flow/test_guards.py` 실행. `pytest-asyncio` fixture loop scope 미설정 경고 1종 출력. R2 연결·반환 계약은 가짜 검색기·runner와 fixture 기반이며 실제 외부 API를 호출하지 않음 |
| R3 미실행 사유 모의 검증 (2026-12-02) | 선택적 `reason` 필드와 R1 색인 실패·자격 검색 실패·정상 0건·질의 생성 불가의 `NOT_RUN` 사유 기록을 보완. `tests/rag/workflow` **163개 통과**, `git diff --check` 통과. 명령: 위와 같은 작업 공간 테스트 저장 경로에서 `.\.venv\Scripts\python.exe -m pytest -q --tb=short tests/rag/workflow`. `pytest-asyncio` fixture loop scope 미설정 경고 출력. 가짜 검색기·runner와 fixture 기반이며 실제 외부 API를 호출하지 않음 |
| 최신 Workflow 회귀 검증 (2026-12-02) | `8e5b624` 기준 `tests/rag/workflow` **196개 통과**. 단계별 진입·UNCONFIRMED·R1 재색인 fallback·R2 질의/NOT_RUN·초기 State 재사용 범위 등을 모의 검색기·runner와 fixture로 검증. 구현 코드 커밋·Push 완료. 실제 R2·R3 검색 및 서버 전체 통합 검증은 이 결과에 포함되지 않음 |
| 미완료 통합 검증 | 최신 R2 106건 자료와 R3 활성 데이터의 실제 검색, 실제 검색 결과의 조건 내부 RRF 통합, LangGraph의 Agent·서버·HITL 전체 실행 검증은 미완료. 앞선 R1 색인·검색 및 R3 합성 질의 임베딩 검증과 모의 테스트를 구분 |

### 2026-11-25 초기 작업의 파일별 기록 (당시 스냅샷)

아래 표는 2026-11-25 당시의 최소 분기 그래프 작업 기록입니다. 현재 구현·검증 범위는 위 표를 기준으로 확인합니다.

| 파일 | 당시 진행한 작업 | 당시 범위 |
|---|---|---|
| `workflow/state.py` | 기존 서비스 응답 스키마와 별개인 내부 `WorkflowState` 정의 | 입력 `eligibility`, 내부 `status`·`workflow_step`·`reason_summary`만 포함 |
| `workflow/routing.py` | `Eligibility.overall`의 세 값에 따라 다음 노드 선택; 값이 없거나 알 수 없으면 오류 | 검증된 Eligibility가 이미 전달됐다고 가정 |
| `workflow/graph.py` | `eligibility`에서 `rfp_analysis`·`early_exit`·`waiting_human`으로 갈라지는 최소 StateGraph 작성; 분기별 상태와 사유 기록 | 모든 경로가 현재 `END`로 끝남. RAG 검색·CrewAI 분석·실제 담당자 재개는 TODO |
| `workflow/__init__.py` | `WorkflowState`, `build_graph` 공개 | 그래프의 최소 진입점 |
| `tests/workflow/test_eligibility_graph.py` | 세 분기와 상태값, 알 수 없는 결과 오류, 두 사유 필드의 혼합 방지 검사 | Codex 보고 기준 워크플로·공통 모듈 테스트 100개 통과 |
| `docs/rag/LangGraph_설계_공유본.md` | 설계 계약과 현재 구현 범위를 구분하고 이 작업 기록 추가 | 문서 수정본을 해당 경로에 반영해야 함; 구현 완료 보고가 아님 |

### 함께 맞출 사항

1. **R2·R3 담당:** PR #9의 106건 활성 데이터·가중 1:2 설정으로 실제 검색을 검증. R2 의미 검색·동일 기관 조회 중 한쪽만 실패할 때는 현재 전체 실패 처리 유지. R3 `FAILED`·`NOT_RUN`은 빈 선례로 진행하고 기존 사례 fallback은 적용하지 않음. R2 질의는 `scope.text` 단독 사용으로 확정·구현.
2. **LangGraph·서버 담당:** 수현님은 그래프 내부 HITL 분기·재개·단계별 재분석 진입, 유진님은 `AgentService._run`의 그래프 실행 전환·서버 API 연동을 담당. `to_review_state()`·기존 `_result()` 연결과 참조 파일 경로 주입을 확인.
3. **결과·오류 계약:** 기존 서비스의 `FAILED` 정책에 맞춰 `WorkflowNodeError.stage`·`cause`를 연결. 부분 State 보존 필요 여부와 R2 검색 상태의 최종 기록·노출 및 “검색 실패로 자료 확인 불가” 표시는 추가 협의.
4. **통합 검증:** 실제 R2·R3 검색과 전체 Agent·서버·HITL 경로 검증. 최신 196개 Workflow 테스트는 모의·fixture 범위.

## 참조

- 공유 문서 「13주차」 탭 7.0~7.4
- `docs/rag/RAG_공통규칙_R1_반영사항.md`
- `docs/rag/RAG_R2_R3_설계_공통규칙_반영사항.md`
- 별도 기존 저장소 `lg-bid-automation`: `contracts/schemas.py`, `agent/flow/flow.py`, `workflow/service.py`, `app/routers/agent_workflow.py`
