# LangGraph 설계 및 R1~R3 연동 사항

> 작성: 홍수현 (LangGraph 담당) 
> 기준: 공유 문서 13주차 탭 7.0~7.4, `docs/rag/`의 R1·R2·R3 설계  
> 성격: 팀 연동 설계와 현재 구현·검증 범위의 구분
> 권장 저장 위치: `docs/langgraph/LangGraph_설계_공유본.md`

## 1. 한 줄 요약

설계상 LangGraph는 **현재 공고의 R1 근거 → R3 자격 선례 → 자격 판정·검증 → RFP 분석 → R2 유사 공고 → 적합도 분석**을 연결합니다. 자격 결과, 검색 장애, 근거 검증 실패, 담당자 결정에 따라 다음 단계를 바꾸고 그 이유를 State에 기록합니다. 현재 그래프에 연결된 범위는 아래에서 별도로 밝힙니다.

현재 브랜치에는 R1·R2·R3 검색 본체와 독립 검색 노드가 있습니다. `build_graph(deps)`는 문서 준비 → R1 자격 검색 → R3 선례 검색 → 기존 자격 Agent·검증 → R1 RFP 검색 → 기존 RFP Agent까지 연결하고, 자격 결과에 따라 조기 종료·담당자 대기·RFP 분석으로 분기합니다. R2의 독립 노드는 아직 이 그래프에 연결되지 않았으며, 매칭·개찰·적합도·결과 저장·담당자 재개까지 포함한 전체 LangGraph 실행은 미완료입니다. 서버 API와 기존 Agent 서비스는 이 저장소에 구현돼 있지만 `build_graph`를 호출하지 않습니다. 아래는 **구현된 함수 / 그래프·Agent·API 연결 / 실제 검증**을 구분합니다.

## 2. 전체 흐름 (13주차 7.2)

| 순서 | 단계 | 입력·출력 및 연결 |
|---:|---|---|
| 1 | 첨부 문서 파싱 | 분석 대상 공고번호·차수의 첨부와 파싱 상태 확보 |
| 2 | R1 자격 근거 검색 | 현재 공고의 참가자격 원문을 자격 판정에 전달. 이전 공고 RFP 연결은 서버의 `resolve_document` 경로에 있으며 LangGraph 노드의 별도 책임은 아님 |
| 3 | R3 자격 선례 검색 | 현재 자격 문장과 관련된 과거 선례를 참고 자료로 전달. 현재 원문 근거를 대체하지 않음 |
| 4 | 자격 판정·검증 | 조건 행별 인용·근거 검증, 실패 행 1회 재작업, 가드 반영 후 `Eligibility.overall` 확정 |
| 5 | RFP 분석 및 필요 시 R1 검색 | 현재 사업의 과업·범위·분야를 정리해 R2 질의에 제공 |
| 6 | R2 후보 검색 | 과업 요약 검색과 동일 기관 후보를 공통 필터 아래 결합 |
| 7 | R2 최종 매칭 | 매칭 Agent가 관련 공고를 최대 5건 선정 |
| 8 | 개찰 결과 조회·집계 | 선정 공고의 개찰 결과는 공개 시점을 확인한 뒤 통계에 사용. 미확보·조회 실패·실제 0건을 구분하며 검색 텍스트에는 넣지 않음 |
| 9 | R2 선정 공고의 적합도 참고 정보 연결 | 선정 공고의 분야별 Y/N·판단 이유·원문 위치를 적합도 분석에 제공 |
| 10 | 적합도 분석·저장 | 현재 RFP를 근거로 판단하고 R2 정보는 참고. 결과를 저장해 최종 화면으로 전달 |

## 3. State에 필요한 정보

| 구분 | 저장 내용 |
|---|---|
| 요청·모드 | `bid_no`, `bid_ord`, 대상 `posted_at`, `business_group_id`, `mode`(`EVALUATION`/`OPERATION`) |
| 문서·검색 | 파싱 상태, R1 원문 근거, R3 선례, R2 후보·최종 선정, 각 검색의 성공·정상 0건·실패·미실행 및 R2 부분 실패 |
| 오류·횟수 | 검색별 `RetrievalError` 정보와 1회 재시도 횟수, R1 기존 방식 대체 기록, **별도의** 자격 조건 행별 재작업 횟수 |
| 판단·후속 자료 | 검증된 `Eligibility`, RFP 요약, 선정 공고의 분야 참고 정보, 개찰 조회 상태·통계, 적합도 결과 |
| 담당자 | 기존 `Eligibility.waiting_reason`, `conditions[]`의 `verdict`·`doc_text`, 내부 처리에 필요한 신호 코드, 담당자 결정·사유 및 실행 상태. 응답의 `signal_code`는 제외 필드이며 Agent 내부의 `signal_codes`와 구분 |

이 표는 **저장할 정보**를 정한 것입니다. 새 Python State 키 전체가 확정됐다는 뜻은 아닙니다. 기존 `Eligibility` 등의 응답 계약을 임의로 변경하지 않습니다.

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

위 공용 모듈과 R별 검색 함수는 현재 소스에 구현돼 있습니다. R2 선정 공고의 분야 참고 정보는 `rag.r2.get_suitability_references()`가 담당하며, `rag/workflow/r2_node.py`의 독립 노드에서 호출할 수 있습니다. 이 R2 노드는 `build_graph`에는 아직 연결되지 않았습니다.


| 경우 | LangGraph 처리 |
|---|---|
| 결과 있음 | R별 결과·출처를 State에 저장하고 후속 Agent에 전달 |
| 정상 0건 | R1 자격은 `[]`·`EMPTY`, R1 RFP는 `""`·`EMPTY`. 다른 검색은 각 반환 계약의 빈 결과를 사용하며 검색 장애와 구분해 진행 |
| 검색 실패 | `RetrievalError(source, reason, message, cause)`를 받음. `retryable=True`일 때 **해당 검색만 1회** 재시도 |
| 최종 실패 | 오류의 `source`, `reason`, `retryable`, `message`, 문자열화한 `cause`와 사유·대체 경로를 기록 |

공용 `make_embedding_client()`는 OpenAI 클라이언트를 `max_retries=0`으로 생성합니다. R1·R3 그래프 노드와 R2 독립 노드는 `retryable=True`인 검색 오류만 한 번 재시도하고 `RetrievalError.to_state()`를 State에 저장합니다. R2의 재시도 정책은 독립 노드에 구현돼 있으나 현재 `build_graph` 경로에서는 실행되지 않습니다. 평가 모드는 `known_at < 대상 posted_at`과 동일 사업 그룹 제외, 운영 모드는 날짜 조건을 적용합니다. 과거 공고 재분석은 평가 모드입니다. 운영 모드의 날짜 미확인 자료를 쓰면 그 사실을 표시합니다.

### R별 0건·최종 실패 경로

| 검색 | 정상 0건 | 최종 실패 |
|---|---|---|
| R1 자격·RFP | 자격 `[]`·`EMPTY`, RFP `""`·`EMPTY`를 Agent에 전달. 빈 결과 자체는 대체 사유가 아님 | 결과 `None`·`FALLBACK`으로 두고 자격은 기존 키워드 상위 8쪽, RFP는 원본 문서 텍스트 최대 40,000자로 대체. 인용 검증·가드 유지 |
| R2 | **검색 결과 0건**으로 기록하고 7~9번 생략 → 10번 | 검색 실패로 자료 확인 불가 기록, 7~9번 생략 → 10번 |
| R3 | 관련 선례 없음으로 기록, 현재 공고 원문과 기존 기준으로 4번 진행 | 실패 사유 기록, 선례 없이 4번 진행 |

`bd7e8ec`의 R1 노드는 색인 최종 실패 시 자격·RFP 검색을 모두 건너뛰고, 자격 검색과 RFP 검색이 각각 최종 실패했을 때도 원본 Agent 입력으로 진행합니다. `RetrievalError.retryable=True`일 때 해당 색인 또는 검색 호출만 한 번 재시도하며, 실패 이유는 `error=RetrievalError.to_state()`와 `"R1 검색 실패, 기존 방식 사용"` WARNING 로그에 남깁니다. 색인 성공 여부는 `r1_index`에 별도로 기록합니다.

| 실패 위치 | State 저장값 | 이후 경로와 대체 기록 |
|---|---|---|
| R1 색인 최종 실패 | `r1_index`: `FAILED`, 색인 시도 1~2회와 색인 오류. `r1_qualification_pages=None`, `r1_qualification`: `FALLBACK`, `attempts=0`, 같은 오류 | 자격 검색은 호출하지 않고 기존 `find_qualification_pages(docs)` 사용. 자격 판정이 `ELIGIBLE`로 RFP 단계까지 가면 RFP 검색도 호출하지 않으며 `r1_rfp_text=None`, `r1_rfp`: `FALLBACK`, `attempts=0`, 같은 오류를 기록하고 기존 `documents_text` 사용. RFP 단계에 가지 않으면 `r1_rfp`는 없음 |
| R1 자격 검색 최종 실패 | `r1_index`: `FOUND`, `r1_qualification_pages=None`, `r1_qualification`: `FALLBACK`, 검색 시도 1~2회와 검색 오류 | 기존 `find_qualification_pages(docs)` 사용. R1 근거가 없어 R3 선례 검색은 `NOT_RUN` |
| R1 RFP 검색 최종 실패 | 기존 색인·자격 상태 보존, `r1_rfp_text=None`, `r1_rfp`: `FALLBACK`, 검색 시도 1~2회와 RFP 검색 오류 | 기존 `documents_text` 사용 |

각 노드는 실패 결과를 반환할 때 `fallback=None`으로 두고, 그래프의 Agent 단계가 원본 입력을 **실제로 선택할 때** 자격은 `original_qualification_pages_selected`, RFP는 `original_documents_text_selected`를 기록합니다. `None`이면 해당 Agent 인자를 넘기지 않아 원본 함수를 사용하고, 정상 0건의 `[]`·`""`는 그대로 넘깁니다. RFP 노드는 원본 Requirements Agent와 같이 제안요청서(`RFP`)를 먼저 놓도록 `docs`를 안정 정렬해 `rfp_context`에 전달하며 State의 문서 순서는 바꾸지 않습니다.

Agent의 **별도 문서 검색 도구**는 현재 R1 결과가 정상 0건이어도 원본 키워드 검색으로 대체하고 실패 WARNING을 남깁니다(`agent/tools/search_tool.py`). 자격·RFP 노드의 `EMPTY` 처리와 다른 이 정책은 담당자 확인이 필요한 별도 사항입니다.

R2에서 의미 검색과 동일 기관 조회 중 일부만 실패하고 후보가 있으면 **부분 실패**와 누락 경로를 기록하고 확보 후보를 7번에 전달하는 것이 초기 구현안입니다. R2 입력 부족에 따른 검색 생략은 **미실행**으로 기록하며 정상 0건과 구분합니다. R2 후보 수(검색 20건·동일 기관 최대 5건)는 평가 후 조정할 시작값입니다.

현재 R3는 R1 자격 문장을 Q2~Q6별로 묶고 조건당 상위 5건을 검색합니다. `text-embedding-3-small`의 `cl100k_base` 토큰 수가 8,191 이하이면 조건당 한 번만 검색합니다. 초과하면 원문 순서를 유지하며 페이지 경계부터 나누고, 단일 페이지가 초과하면 유니코드 문자 경계에서 추가 분할합니다. 분할 질의를 순서대로 이어 붙이면 기존 질의와 정확히 같습니다. 토크나이저는 공식 `tiktoken.encoding_for_model`로 초기화합니다. 첫 실행에는 `tiktoken` 캐시 상태에 따라 공식 데이터 다운로드가 필요할 수 있습니다.

분할 검색 결과는 조건 내부에서 ID 중복을 제거하고 공통 RRF 순위로 통합해 조건당 최대 5건으로 만듭니다. 분할되지 않은 조건은 기존 검색 순서를 그대로 사용합니다. 그런 다음 Q2~Q6의 결과를 기존 순위·조건 순서대로 교차 병합해 **최종 선례 최대 5건**을 Agent에 전달합니다. 각 분할 질의의 토큰 수·시도 횟수·오류는 `r3_query_status`, 조건별 집계는 `r3_condition_status`에 기록합니다. 일부 분할이 실패해도 확보한 결과는 사용하며 실패 기록은 보존합니다.

R2 **검색 후보는 있었으나 최종 매칭 결과가 0건**인 경우에는 검색 0건과 구분해 선정 공고 없음으로 기록합니다. 두 경우 모두 개찰 결과 조회와 분야 참고 정보 연결(8~9번)을 생략하고, 현재 공고 원문으로 10번 적합도 분석을 계속합니다.

## 5. 자격 근거 검증·담당자 분기

인용 대조(`check_quote`), 근거 검증 Agent, 가드와 조건 행 재작업은 기존 `judge_eligibility` Flow 함수에 구현돼 있습니다. `build_graph(deps)`는 이 함수를 호출해 최종 `Eligibility.overall`로 분기합니다. `build_graph()`를 deps 없이 호출하는 경로는 호출자가 검증된 Eligibility를 입력했다고 가정하고 분기만 수행합니다. 검색 재시도 횟수와 조건 행 재작업 횟수는 별개입니다.

| 최종 결과 | 다음 단계 |
|---|---|
| `ELIGIBLE` | 5번 RFP 분석 |
| `INELIGIBLE` | 사유 저장 후 `EARLY_EXIT` |
| `NEEDS_CHECK` | 확인 사유 저장 후 `WAITING_HUMAN` |

현재 분기 코드에서는 `INELIGIBLE`이면 `early_exit_reason`만, `NEEDS_CHECK`이면 `waiting_reason`만 내부 State의 `reason_summary`에 기록합니다. 값이 없으면 다른 분기의 사유를 대신 사용하지 않습니다. 기존 서비스의 전체 `AnalysisResult` 조립·저장과 담당자 재개는 아직 연결되지 않았습니다.

담당자 확인 결정값과 최종 결정 API의 의미는 기존 API·스키마 계약을 따릅니다. 관련 API와 `CrewBidReviewAgent.resume()`는 이 저장소에 있으나 LangGraph의 `waiting_human` 노드에는 연결되지 않았습니다. LangGraph 체크포인트를 통한 중단·재개도 구현되지 않았습니다.

`contracts.schemas.Status`는 실행 상태, `Eligibility.overall`은 자격 결과를 뜻하며 두 타입 모두 이 저장소에 정의돼 있습니다.

## 6. 현재 소스와 남은 연동

| 구분 | 현재 상태 |
|---|---|
| 검색 본체·독립 노드 | 최신 main의 R1 색인·검색 본체와 R2·R3 검색 본체 유지. R1 자격·RFP 노드는 `bd7e8ec`에서 현재 문서 전달, 색인 실패 후 검색 생략, RFP 우선 정렬, 실패 State·로그를 반영. R3 선례, R2 후보·분야 참고의 독립 노드와 상태·재시도 처리 유지 |
| 실제 `build_graph(deps)` 연결 | 문서 준비 → R1 자격 → R3 선례 → 기존 자격 Agent·검증을 연결. R3는 R1의 Q2~Q6 근거로 조건별 질의를 만들고 긴 질의를 토큰 상한에 맞춰 분할하며 최종 선례는 최대 5건. `ELIGIBLE`이면 R1 RFP 검색 → 기존 RFP Agent, `INELIGIBLE`이면 `early_exit`, `NEEDS_CHECK`이면 `waiting_human`으로 진행 |
| `build_graph()` 분기 전용 경로 | deps 없이 호출하면 입력된 Eligibility로 세 결과 경로를 선택. Agent·검색은 실행하지 않음 |
| R2·전체 통합 | R2 독립 노드는 구현됐지만 그래프에는 없음. R2 후보·매칭·개찰·분야 참고와 최종 적합도 Agent·결과 저장을 LangGraph에 연결하는 작업은 미완료. 기존 Flow와 서버 경로의 구현과 구분 |
| 서버 API·담당자 재개 | API 및 기존 Agent 재개 코드는 이 저장소에 존재. `service._run`은 현재 `BidReviewFlow.kickoff`를 실행하며 LangGraph 실행 경로 전환은 미완료. HITL 및 LangGraph 체크포인트 재개도 없음 |
| 이전 실제 API·데이터 검증 | 앞선 검증에서 R1 테스트 공고 `fx_kosaf_ismp`의 실제 색인 10건, 검색 `FOUND`·1회·근거 9쪽, 실패 시 `FALLBACK`·`None`을 확인. R1 결과로 만든 R3 Q2~Q6 질의는 각 587·587·622·357·566토큰으로 확인. 토큰 한도 검증용 합성 질의 8,208토큰을 실제 분할 함수로 8,190·19토큰의 두 조각으로 나눴고, 원문 보존과 8,191토큰 상한 준수, 각 조각의 실제 OpenAI 임베딩 성공(`embedding_ok=True`, API 측정 8,190·19토큰)을 확인. 이번 `bd7e8ec` 회귀 테스트에서 API를 재호출한 결과는 아니며, 기존 오류 공고를 그대로 재현한 검증도 아님 |
| 이전 Mock 회귀 테스트 보고 | 가짜 검색기·runner를 사용한 관련 회귀 테스트 145개 통과로 보고됨. 당시의 정확한 실행 명령과 테스트 범위는 현재 확인되지 않음 |
| 2026-12-01 커밋 직전 재검증 | `tests/rag/workflow` 120개 통과, 실패 0개. 실행 명령: `.\.venv\Scripts\python.exe -m pytest tests/rag/workflow -q --disable-warnings --tb=short`. `pytest-asyncio` 설정 관련 경고 1종 확인 |
| `bd7e8ec` 모의 회귀 검증 (2026-12-01) | `tests/rag/workflow` **128개 통과**, `tests/agent/agents/test_r1_optional_args.py` **13개 통과**, 실패 0개. 명령: `.\.venv\Scripts\python.exe -m pytest tests/rag/workflow -q --disable-warnings --tb=short` 및 `.\.venv\Scripts\python.exe -m pytest tests/agent/agents/test_r1_optional_args.py -q --disable-warnings --tb=short`. 가짜 임베딩·Agent runner·R3와 임시 Chroma를 사용한 검증이며 실제 OpenAI API를 호출하지 않음. 두 실행에서 `pytest-asyncio`의 fixture loop scope 미설정 경고 1종이 출력됨. `--disable-warnings`를 사용해 전체 경고 건수는 집계하지 않음 |
| 미완료 통합 검증 | 실제 R3 선례 검색, 실제 검색 결과의 조건 내부 RRF 통합, R2·최종 적합도 Agent·서버·HITL까지의 LangGraph 전체 통합 검증은 미완료 |

### 2026-11-25 초기 작업의 파일별 기록 (당시 스냅샷)

아래 표는 2026-11-25 당시의 최소 분기 그래프 작업 기록입니다. 현재 구현·검증 범위는 위 표를 기준으로 확인합니다.

| 파일 | 당시 진행한 작업 | 당시 범위 |
|---|---|---|
| `rag/workflow/state.py` | 기존 서비스 응답 스키마와 별개인 내부 `WorkflowState` 정의 | 입력 `eligibility`, 내부 `status`·`workflow_step`·`reason_summary`만 포함 |
| `rag/workflow/routing.py` | `Eligibility.overall`의 세 값에 따라 다음 노드 선택; 값이 없거나 알 수 없으면 오류 | 검증된 Eligibility가 이미 전달됐다고 가정 |
| `rag/workflow/graph.py` | `eligibility`에서 `rfp_analysis`·`early_exit`·`waiting_human`으로 갈라지는 최소 StateGraph 작성; 분기별 상태와 사유 기록 | 모든 경로가 현재 `END`로 끝남. RAG 검색·CrewAI 분석·실제 담당자 재개는 TODO |
| `rag/workflow/__init__.py` | `WorkflowState`, `build_graph` 공개 | 그래프의 최소 진입점 |
| `tests/rag/workflow/test_eligibility_graph.py` | 세 분기와 상태값, 알 수 없는 결과 오류, 두 사유 필드의 혼합 방지 검사 | Codex 보고 기준 워크플로·공통 모듈 테스트 100개 통과 |
| `docs/rag/LangGraph_설계_공유본.md` | 설계 계약과 현재 구현 범위를 구분하고 이 작업 기록 추가 | 문서 수정본을 해당 경로에 반영해야 함; 구현 완료 보고가 아님 |

### 함께 맞출 사항

1. **R1~R3 담당:** 실제 retriever 모듈·함수·인자·반환 형식과 오류 경로가 문서 계약에 맞는지 공유. R1 정상 0건·대체 경로 및 R2 부분 실패 시 반환 형태를 확인.
2. **기존 Agent 담당:** `lg-bid-automation`의 자격 판정·RFP·매칭·적합도 함수와 응답 계약을 확인하고, 새 그래프에서 호출할 연동 방식을 결정. 기존 응답 계약과 가드를 유지.
3. **LangGraph 담당:** 현재 R1·R3·자격 Agent·RFP Agent까지 연결된 그래프에 R2 후속 흐름과 기존 서비스의 Stage·Status·결과 저장을 연결할 방법을 확인. 검색 재시도와 조건 행 재작업 기록은 각각 유지.
4. **담당자 확인:** 기존 `ResumeRequest` 재실행 방식을 유지할지, LangGraph 체크포인트 기반 중단·재개로 바꿀지 결정. 어느 방식이든 `continue / hold / exclude`의 기존 API 의미를 유지.
5. **R2 후속:** 선정 결과가 없을 때 8~9번 생략, 개찰 자료가 없거나 조회에 실패해도 선정 공고의 분야 참고 정보를 10번에 전달하는 경로를 확인.

## 참조

- 공유 문서 「13주차」 탭 7.0~7.4
- `docs/rag/RAG_공통규칙_R1_반영사항.md`
- `docs/rag/RAG_R2_R3_설계_공통규칙_반영사항.md`
- 별도 기존 저장소 `lg-bid-automation`: `contracts/schemas.py`, `agent/flow/flow.py`, `agent/service.py`, `app/routers/agent_workflow.py`
