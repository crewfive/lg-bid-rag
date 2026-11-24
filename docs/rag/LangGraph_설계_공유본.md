# LangGraph 설계 및 R1~R3 연동 사항

> 작성: 홍수현 (LangGraph 담당) 
> 기준: 공유 문서 13주차 탭 7.0~7.4, `docs/rag/`의 R1·R2·R3 설계  
> 성격: 팀 연동을 위한 설계 보고. 구현 완료 보고가 아님  
> 권장 저장 위치: `docs/langgraph/LangGraph_설계_공유본.md`

## 1. 한 줄 요약

LangGraph는 **현재 공고의 R1 근거 → R3 자격 선례 → 자격 판정·검증 → RFP 분석 → R2 유사 공고 → 적합도 분석**을 연결합니다. 자격 결과, 검색 장애, 근거 검증 실패, 담당자 결정에 따라 다음 단계를 바꾸고 그 이유를 State에 기록합니다.

현재 확인한 작업 트리에는 `rag/common/` 공용 모듈과 R1~R3 설계 문서가 있고, 새 `rag/workflow/`에 자격 결과 분기용 최소 StateGraph가 미커밋으로 작성돼 있습니다. R1~R3 검색 본체, 기존 Agent 호출, 담당자 재개 및 전체 분석 그래프는 아직 없습니다. 기존 업무 Agent와 담당자 확인 API는 별도 `lg-bid-automation`의 연동 대상입니다. 아래는 **현재 구현 / 문서상의 계약 / 연동 확인**을 구분합니다.

## 2. 전체 흐름 (13주차 7.2)

| 순서 | 단계 | 입력·출력 및 연결 |
|---:|---|---|
| 1 | 첨부 문서 파싱 | 분석 대상 공고번호·차수의 첨부와 파싱 상태 확보 |
| 2 | R1 자격 근거 검색 | 현재 공고의 참가자격 원문을 자격 판정에 전달. 설계 문서에 따르면 분석 차수에 RFP가 없으면 이전 공고의 RFP를 찾아 `file_id="prev_rfp"`로 포함. 이 저장소에는 `resolve_document` 연동이 없음 |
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

RAG 문서의 연동 계약은 `retrieve(query, filters, top_k) -> [{id, text, score, metadata}]`입니다. `filters`는 `mode`, 정수 YYYYMMDD인 `target_posted_at`을 받으며, `target_business_group_id`는 평가 모드에서 필수이고 운영 모드에서는 생략할 수 있습니다. R1 전용으로 `bid_no`, `bid_ord`를 추가합니다. 공용 `rag/common/`에는 `RetrievalError`, `validate_filters`, `build_where`, `build_predicate` 등이 구현돼 있습니다. 실제 R별 `retrieve` 함수 및 import 경로는 검색 본체 구현 후 확인합니다.

### 현재 `rag.common`에서 export되는 이름

| 용도 | 현재 소스에서 확인한 함수·클래스 | LangGraph 연결 시 사용처 |
|---|---|---|
| 날짜·메타데이터 | `to_yyyymmdd`, `prepare_leak_metadata`, `date_unverified` | 날짜 정규화와 누출 방지 메타데이터, 운영 모드의 날짜 미확인 표시 |
| 필터 | `validate_filters`, `build_where`, `build_predicate` | 검색 입력 검증과 벡터·BM25 조회 전 후보 필터 |
| 오류 | `RetrievalError`, `from_exception`, `RetrievalError.to_state()` | 검색 오류 분류, State 직렬화, 검색별 재시도 판단 |
| 검색 공통 도구 | `chroma_path`, `make_embedding_client`, `rrf` | R별 retriever에서 저장 경로·임베딩 클라이언트·검색 순위 결합 |
| 파일 형식 | `detect_format` | 첨부 형식 판별. 본문 파서가 아님 |

위 이름은 소스의 export로 확인했으나, 해당 검토 환경에는 `python`·`py` 실행기가 없어 실제 import 실행은 검증하지 못했습니다. `retrieve`와 R2의 `attach_suitability_reference()`는 설계 문서상의 명칭이며 현재 `rag/`에 구현되어 있지 않습니다.


| 경우 | LangGraph 처리 |
|---|---|
| 결과 있음 | R별 결과·출처를 State에 저장하고 후속 Agent에 전달 |
| 정상 0건 | 빈 리스트 `[]`로 받음. 검색 장애와 구분해 R별 경로로 진행 |
| 검색 실패 | `RetrievalError(source, reason, message, cause)`를 받음. `retryable=True`일 때 **해당 검색만 1회** 재시도 |
| 최종 실패 | 오류의 `source`, `reason`, `retryable`, `message`, 문자열화한 `cause`와 사유·대체 경로를 기록 |

공용 `make_embedding_client()`는 OpenAI 클라이언트를 `max_retries=0`으로 생성합니다. R별 검색 본체가 아직 없어 모든 검색 경로의 내부 재시도 여부는 확인할 수 없습니다. 그래프에서는 검색별 1회 재시도를 설계하고, 예외 객체를 State에 직접 넣지 않고 `RetrievalError.to_state()` 등의 공용 구현을 사용합니다. 평가 모드는 `known_at < 대상 posted_at`과 동일 사업 그룹 제외, 운영 모드는 날짜 조건을 적용합니다. 과거 공고 재분석은 평가 모드입니다. 운영 모드의 날짜 미확인 자료를 쓰면 그 사실을 표시합니다.

### R별 0건·최종 실패 경로

| 검색 | 정상 0건 | 최종 실패 |
|---|---|---|
| R1 | 확보 원문과 기존 판정·보류 규칙으로 진행 | 참가자격은 기존 키워드 상위 8쪽, RFP는 최대 40,000자, 문서 검색 도구는 키워드 상위 3쪽으로 대체하고 기록. 인용 검증·가드 유지 |
| R2 | **검색 결과 0건**으로 기록하고 7~9번 생략 → 10번 | 검색 실패로 자료 확인 불가 기록, 7~9번 생략 → 10번 |
| R3 | 관련 선례 없음으로 기록, 현재 공고 원문과 기존 기준으로 4번 진행 | 실패 사유 기록, 선례 없이 4번 진행 |

R2에서 의미 검색과 동일 기관 조회 중 일부만 실패하고 후보가 있으면 **부분 실패**와 누락 경로를 기록하고 확보 후보를 7번에 전달하는 것이 초기 구현안입니다. R2 입력 부족에 따른 검색 생략은 **미실행**으로 기록하며 정상 0건과 구분합니다. 후보 수(검색 20건·동일 기관 최대 5건, R3 초기 10건)는 평가 후 조정할 시작값입니다.

R2 **검색 후보는 있었으나 최종 매칭 결과가 0건**인 경우에는 검색 0건과 구분해 선정 공고 없음으로 기록합니다. 두 경우 모두 개찰 결과 조회와 분야 참고 정보 연결(8~9번)을 생략하고, 현재 공고 원문으로 10번 적합도 분석을 계속합니다.

## 5. 자격 근거 검증·담당자 분기

인용 대조(`check_quote`), 근거 검증 Agent, 가드와 조건 행 재작업은 유지할 **연동 설계**입니다. 검증 실패한 조건 행만 한 번 재작업하고 재검증하며, 다시 실패하면 그 행을 확인 필요로 기록합니다. 모든 조건을 반영해 최종 `Eligibility.overall`을 확정한 뒤 분기해야 합니다. 검색 재시도 횟수와 조건 행 재작업 횟수는 별개입니다. 현재 그래프는 **호출자가 검증된 Eligibility를 입력했다고 가정한 자격 결과 분기만** 구현했으며, 인용 검증과 Agent 호출은 연결되지 않았습니다.

| 최종 결과 | 다음 단계 |
|---|---|
| `ELIGIBLE` | 5번 RFP 분석 |
| `INELIGIBLE` | 사유 저장 후 `EARLY_EXIT` |
| `NEEDS_CHECK` | 확인 사유 저장 후 `WAITING_HUMAN` |

현재 분기 코드에서는 `INELIGIBLE`이면 `early_exit_reason`만, `NEEDS_CHECK`이면 `waiting_reason`만 내부 State의 `reason_summary`에 기록합니다. 값이 없으면 다른 분기의 사유를 대신 사용하지 않습니다. 기존 서비스의 전체 `AnalysisResult` 조립·저장과 담당자 재개는 아직 연결되지 않았습니다.

별도 `lg-bid-automation`의 API·스키마에 대한 문서상 설명에 따르면 담당자 확인 결정값은 `continue / hold / exclude`이며, 최종 결정 API의 `proceed / hold / exclude`와 구분합니다. `HumanReviewRequest.decision`, `HumanVerdict`, `CrewBidReviewAgent.resume()`, `Stage`의 실제 정의와 동작은 이 저장소에서 검증하지 못했습니다. LangGraph 체크포인트를 통한 중단·재개도 이 저장소에는 구현되지 않았습니다.

문서상 `contracts.schemas.Status`는 `RUNNING`, `WAITING_HUMAN`, `EARLY_EXIT`, `DONE`, `FAILED`입니다. `Eligibility.overall`은 자격 결과, `Status`는 실행 상태를 뜻합니다. 두 타입의 실제 정의는 별도 저장소에서 확인해야 합니다.

## 6. 현재 소스와 남은 연동

| 구분 | 현재 상태 |
|---|---|
| 공용 모듈 | `rag/common/`이 팀 저장소 `main`에 있음 |
| R1~R3 | 검색 인터페이스는 설계 문서에 있음. 검색 본체는 `main`에 없음 |
| 자격 결과 분기 | 새 `rag/workflow/state.py`, `routing.py`, `graph.py`, `__init__.py`에 내부 `WorkflowState`와 최소 StateGraph 구현. `ELIGIBLE → rfp_analysis`, `INELIGIBLE → early_exit`, `NEEDS_CHECK → waiting_human` 경로를 선택 |
| 분기 상태·사유 | `rfp_analysis`는 `RUNNING`, `early_exit`는 `EARLY_EXIT`, `waiting_human`은 `WAITING_HUMAN`을 내부 State에 기록. 조기 종료는 `early_exit_reason`, 담당자 대기는 `waiting_reason`만 `reason_summary`로 전달. 이는 기존 서비스의 전체 결과 저장이 아님 |
| 실행 경계 | 현재 네 노드는 모두 `END`로 연결됨. `rfp_analysis`는 실제 RFP 분석을 수행하지 않는 연동 경계이고, `waiting_human`은 체크포인트 중단·재개를 수행하지 않음 |
| 전체 그래프 | R1~R3 호출, 기존 CrewAI 자격 판정·검증 및 RFP Agent, 검색 재시도, 근거 재작업, R2 후속 분기, 담당자 재개, 결과 저장은 미구현 |
| 확인 | `tests/rag/workflow/test_eligibility_graph.py`에 세 분기와 사유 필드 혼합 방지 검사 추가. 보고된 워크플로·공통 모듈 테스트 100개 통과. 새 workflow 파일과 테스트는 아직 미커밋 |

### 이번 작업의 파일별 기록 (2026-11-25)

아래 구현 파일은 `lg-bid-rag` 작업 트리에 **새로 작성한 미커밋 파일**입니다. 기존 RAG 공용 코드와 기존 CrewAI 저장소의 코드는 이 작업에서 수정하지 않았습니다.

| 파일 | 이번에 진행한 작업 | 현재 범위 |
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
3. **LangGraph 담당:** 현재 최소 분기 그래프를 실제 검색·자격 검증·RFP 분석 흐름으로 확장하고, 검색 재시도와 조건 행 재작업을 State에서 각각 관리. 내부 `workflow_step`·`status`를 기존 서비스의 Stage·Status 및 결과 저장과 연결할 방법을 확인.
4. **담당자 확인:** 기존 `ResumeRequest` 재실행 방식을 유지할지, LangGraph 체크포인트 기반 중단·재개로 바꿀지 결정. 어느 방식이든 `continue / hold / exclude`의 기존 API 의미를 유지.
5. **R2 후속:** 선정 결과가 없을 때 8~9번 생략, 개찰 자료가 없거나 조회에 실패해도 선정 공고의 분야 참고 정보를 10번에 전달하는 경로를 확인.

## 참조

- 공유 문서 「13주차」 탭 7.0~7.4
- `docs/rag/RAG_공통규칙_R1_반영사항.md`
- `docs/rag/RAG_R2_R3_설계_공통규칙_반영사항.md`
- 별도 기존 저장소 `lg-bid-automation`: `contracts/schemas.py`, `agent/flow/flow.py`, `agent/service.py`, `app/routers/agent_workflow.py`
