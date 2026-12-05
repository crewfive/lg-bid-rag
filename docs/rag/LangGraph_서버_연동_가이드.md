# LangGraph 서버 연동 가이드

> 초기 설계 기준: 2026-12-02, `langgraph-main-integration` `8e5b624`. 아래의 서버 실행·그래프 구조 설명은 2026-12-06 `d01a8b3` 기준이다.
> 과거 검증 기록: 2026-12-02 `tests/rag/workflow` 196개 통과. 당시 실제 검색·서버 실행 확인은 6-1에 기록한다. 이 수치는 현재 HEAD의 검증 결과가 아니다.
> 역할: 수현 — LangGraph 내부 분기·재개·단계별 진입. 유진 — `AgentService` 실행 경로 전환 및 서버 API 연결. 입력·반환 계약은 공동 협의.

## 1. 서버 연동에 필요한 핵심 함수

| 구분 | 호출 항목 | 역할 |
|---|---|---|
| 서버 실행 경계 | `build_initial_state()`, `build_graph()`, 컴파일된 그래프의 `stream()`, `to_review_state()` | 새 State 구성 → 마지막 State까지 그래프 실행 → 기존 `ReviewState` 변환 |
| 서버 의존성 | `FlowDeps` | 기존 runner·문서·개찰 공급자·지식·진행 알림 전달 |
| 서버 오류 경계 | `WorkflowNodeError` | 노드 예외의 실행 단계와 원인 전달 |
| 내부 형식 | `WorkflowState` | 그래프 입력·출력 State. 서버가 필드를 직접 조립할 필요 없이 `build_initial_state()` 사용 |

현재 서비스는 `BidReviewFlow.kickoff()` 대신 LangGraph를 실행한다. 아래 예시는 현재 서버 실행 경로의 **핵심 호출 형태**다. 상세 구조는 [설계 공유본](LangGraph_설계_공유본.md)을 참고한다.

전체 `WorkflowState`는 단계 간 전달과 서비스 반환에 필요한 문서, 자격, RFP 요약, R2 매칭, 적합도, 검색 상태를 담는다. 자격·RFP·적합도 분석은 각각 `eligibility_graph()`·`rfp_graph()`·`fitness_graph()` 서브그래프에서 실행된다. 초안, 검증 실패 항목, 재작업 횟수 등은 각 서브그래프의 내부 State에 두고, 완성된 결과만 전체 그래프의 `WorkflowState`로 돌려준다. 따라서 서비스는 내부 초안 State를 직접 조립하거나 반환하지 않는다.

자격 서브그래프는 초안의 근거를 검증하고 누락·검증 실패 항목이 있으며 `rework_limit`에 도달하지 않았을 때 해당 항목을 재작업한 뒤 다시 검증한다. 그 외에는 제한 조건 판정으로 진행한다. RFP 서브그래프도 초안 근거 검증에 실패한 항목이 있고 재작업 가능할 때만 재작성·재검증한 뒤 요약한다. 적합도 서브그래프는 과거 이력·경쟁 정보와 기준을 모아 기준 판정(LLM) → 점수 계산(코드) → 해석(LLM) 순서로 실행한다. 적합도에는 위의 근거 재작업 분기가 없다.

## 2. 상세 함수 계약

| 항목·위치 | 정확한 시그니처 또는 구조 | 입력·반환 및 사용 |
|---|---|---|
| [`build_initial_state`](../../workflow/graph.py) (`workflow` 또는 `workflow.graph`에서 import, 73행) | `build_initial_state(request: AnalyzeRequest, *, entry_stage: Stage = Stage.ELIGIBILITY, previous_result: AnalysisResult \| None = None, eligibility: Eligibility \| None = None, human_notes: list[str] \| None = None) -> WorkflowState` | `request` 필수. 나머지는 키워드 선택 입력. 단계별로 필요한 이전 결과만 새 dict에 담는다. `eligibility`를 주면 `previous_result.eligibility`보다 우선한다. 후속 단계의 필수 결과·자격 조건을 검증하고 `ValueError`를 낸다. |
| [`build_graph`](../../workflow/graph.py) (`workflow` 또는 `workflow.graph`에서 import, 240행) | `build_graph(deps: FlowDeps \| None = None, *, reference_path: str \| None = None, r2_reference_path: str \| None = None)` | `deps`를 주면 기존 Agent·RAG를 연결한 컴파일된 그래프를 반환한다. 이 경우 R3 `reference_path`는 **그래프 구성 시 필수**다. `deps=None`은 검증된 Eligibility를 호출자가 넣는 분기 전용 그래프이므로 서버의 전체 분석용이 아니다. |
| `graph.stream` (LangGraph `CompiledStateGraph` 메서드) | `graph.stream(initial_state, stream_mode="values")` | `WorkflowState`를 입력하고 각 단계의 State를 순서대로 받는다. 서비스는 마지막 State를 보관해 정상 종료와 실패 결과에 사용한다. 동기 실행이므로 async 서비스에서 스레드로 실행한다. 노드 예외는 5절 참고. 별도 실행 진입 함수·interrupt·checkpointer는 사용하지 않는다. |
| [`to_review_state`](../../workflow/result_adapter.py) (`workflow.result_adapter`에서 import, 9행) | `to_review_state(state: WorkflowState) -> ReviewState` | 종료 State만 변환. `DONE`에는 문서·자격·RFP 요약·적합도 결과가 필요하다. `WAITING_HUMAN`·`EARLY_EXIT`에는 문서·자격이 필요하다. `FAILED`에는 `state['error']`의 `AgentError`가 필요하다. `retrieval_status`는 변환하지 않는다. |
| [`WorkflowNodeError`](../../workflow/graph.py) (`workflow.graph`에서 import, 21행) | `WorkflowNodeError(stage: Stage, cause: Exception)`; 속성 `stage`, `cause` | `_at_stage`로 감싼 노드 예외에서 발생. `graph.stream()`이 예외로 종료해도 실패 단계와 원인 예외를 확인할 수 있다. 진입 라우팅의 `ValueError` 등 모든 오류가 이 형식인 것은 아니다. |
| [`WorkflowState`](../../workflow/state.py) (`workflow` 또는 `workflow.state`에서 import, 31행) | `TypedDict`; 모든 필드는 `NotRequired` | 주요 키: `request`, `entry_stage`, `human_notes`, `documents`, `eligibility`, `rfp_summary`, `is_sw_project`, `sw_basis`, `questions`, `fitness`, `stage`, `status`, `error`, `bid_result_queried`, `retrieval_status`, R1·R2·R3 내부 결과. 내부 상태 형식이며 기존 응답 스키마가 아니다. |
| [`FlowDeps`](../../agent/flow/flow.py) (`agent.flow.flow`에서 import, 87행) | `@dataclass` `FlowDeps(runner: AgentRunner, doc_source: DocumentSource, bid_source: BidResultSource, knowledge: Knowledge, progress: Callable[[Stage, str], None], rework_limit: int = 1)` | 앞 다섯 의존성 필수, `rework_limit` 선택. 서비스의 기존 `self.runner`, `self.doc_source`, `self.bid_source`, `self.knowledge`, `self.settings.rework_limit` 및 기존 진행 callback을 재사용한다. |

`AnalyzeRequest`, `AnalysisResult`, `ResumeRequest`, `ReanalyzeRequest`, `Eligibility`, `Stage`, `Status`, `AgentError`는 [`contracts.schemas`](../../contracts/schemas.py)에 있다. `ResumeRequest`는 `request_id`, `analyze_request`, `previous_result`, `human_review`; `ReanalyzeRequest`는 `request_id`, `analyze_request`, `previous_result`, `from_stage`, `reason`, `requested_by`를 갖는다. 기존 요청·응답 스키마를 바꾸지 않는다.

## 3. 실행 목적별 호출 형태

아래 코드는 `GraphBidReviewAgent._run()` 내부에서 의존성 구성·진행 callback·로그를 생략하고 핵심 실행·오류 경계만 보인다.

```python
from workflow import build_graph, build_initial_state
from workflow.result_adapter import to_review_state

# deps = FlowDeps(runner=self.runner, doc_source=self.doc_source,
#                 bid_source=self.bid_source, knowledge=self.knowledge,
#                 progress=progress, rework_limit=self.settings.rework_limit)
# self.settings.r3_reference_path: 검증된 R3 참고 JSON 경로 (필수)
# self.settings.r2_reference_path: R2 분야 참고 JSON 경로 (선정 공고 참고 조회 시 필요)
# _run() 내부: state는 analyze/resume/reanalyze가 만든 State
last = state
def run_graph():
    nonlocal last
    graph = build_graph(deps, reference_path=self.settings.r3_reference_path,
                        r2_reference_path=self.settings.r2_reference_path)
    for last in graph.stream(state, stream_mode="values"):
        pass

try:
    await asyncio.to_thread(run_graph)
    result = self._result(request_id, to_review_state(last), started, None)
except Exception as exc:
    stage = exc.stage if isinstance(exc, WorkflowNodeError) else Stage(last.get("stage", state["entry_stage"]))
    cause = exc.cause if isinstance(exc, WorkflowNodeError) else exc
    error = _error_for(cause, stage)
    failed = to_review_state({**last, "status": Status.FAILED, "stage": stage, "error": error})
    result = self._result(request_id, failed, started, error)
```

현재 그래프는 노드 예외를 자동으로 `FAILED` State로 바꾸지 않는다. 서비스가 마지막 State에 `AgentError`를 넣어 변환하며, 상세 반환 정책은 5절을 따른다.

```python
# 1. 최초 분석: 모든 단계 실행
initial_state = build_initial_state(request)

# 2. HITL 1 계속 진행: 기존 resume()의 검증과 담당자 판단 반영을 유지
prev = resume_request.previous_result
req = resume_request.analyze_request
review = resume_request.human_review
# prev.eligibility 필수; ELIGIBLE/INELIGIBLE에는 reason 필수 (기존 검증)
reviewed = _apply_human_review(prev.eligibility, review)
if reviewed.overall is Overall.INELIGIBLE:
    # 아래 3번처럼 기존 resume()의 즉시 EARLY_EXIT 반환 분기를 그대로 사용
    return AnalysisResult(
        notice_id=req.notice_id, notice=NoticeInfo.from_notice(req.notice),
        status=Status.EARLY_EXIT, stage=Stage.ELIGIBILITY,
        ai_opinion=AiOpinion.RECOMMEND_EXCLUDE,
        reason_summary=reviewed.early_exit_reason, attachments=prev.attachments,
        eligibility=reviewed, meta=self._meta(_now(), False))
else:
    initial_state = build_initial_state(
        resume_request.analyze_request, entry_stage=Stage.RFP_ANALYSIS,
        eligibility=reviewed, human_notes=_human_notes(review=review))

# 3. HITL 1 제외·보류: 그래프 호출 없음
# exclude: 기존 resume()의 _apply_human_review() 후 즉시 EARLY_EXIT 반환.
# hold: 기존 서버 API가 담당자 응답을 저장하고 WAITING_HUMAN 유지.

# 4. 자격 재분석: 이전 자격·RFP·검색 결과를 재사용하지 않음
initial_state = build_initial_state(
    reanalyze_request.analyze_request, entry_stage=Stage.ELIGIBILITY,
    human_notes=_human_notes(
        review=(reanalyze_request.previous_result.eligibility.human_review
                if reanalyze_request.previous_result.eligibility else None),
        req=reanalyze_request))

# 5. RFP 재분석: 기존 Eligibility만 유지
initial_state = build_initial_state(
    reanalyze_request.analyze_request, entry_stage=Stage.RFP_ANALYSIS,
    previous_result=reanalyze_request.previous_result,
    human_notes=_human_notes(
        review=(reanalyze_request.previous_result.eligibility.human_review
                if reanalyze_request.previous_result.eligibility else None),
        req=reanalyze_request))

# 6. 적합도 재분석: 기존 Eligibility와 RfpSummary 유지
initial_state = build_initial_state(
    reanalyze_request.analyze_request, entry_stage=Stage.FITNESS,
    previous_result=reanalyze_request.previous_result,
    human_notes=_human_notes(
        review=(reanalyze_request.previous_result.eligibility.human_review
                if reanalyze_request.previous_result.eligibility else None),
        req=reanalyze_request))
```

`_apply_human_review()`와 `_human_notes()`는 [`workflow.service`](../../workflow/service.py)의 기존 함수다. `resume()`·`reanalyze()`는 현행 검증과 `_invalid()` 반환을 유지해 호출한다. 후속 단계의 Eligibility는 `overall == ELIGIBLE` **또는** `unconfirmed=True`여야 하며, FITNESS에는 `previous_result.rfp_summary`가 필요하다. `build_initial_state()`도 동일한 단계 진입 조건을 검증하지만 서비스의 기존 `FAILED` 결과 정책을 대체하지 않는다.

| 목적 | 새로 실행 | 생략·재사용 |
|---|---|---|
| 최초/자격 재분석 | 문서 → R1 자격 색인·검색 → R3 → 자격 판정 → 자격 결과에 따라 RFP·R2·적합도 | 자격 재분석은 기존 결과를 복사하지 않음 |
| HITL 계속/RFP 재분석 | 문서 → **R1 RFP 색인 준비** → R1 RFP 검색 → RFP Agent → R2·매칭·적합도 | 기존 Eligibility 사용; R1 자격 검색·R3·자격 Agent 생략 |
| 적합도 재분석 | 문서 → R2 후보 → 조건부 매칭 또는 개찰 조회 → 분야 참고 → 적합도 서브그래프 | 기존 Eligibility·RfpSummary 사용; 자격 및 RFP 분석 경로 생략 |
| HITL 제외/보류 | 그래프 실행 없음 | 기존 서비스/API의 즉시 종료·대기 처리 |

매번 새 State에는 요청·진입 단계·메모와 단계별 필수 이전 결과만 들어간다. 이전 문서, 검색 상태·후보, 질문, 적합도 등 후속 결과는 복사하지 않는다. 문서는 그래프에서 다시 준비한다. RFP 재진입의 R1 색인 실패 시 R1 검색을 건너뛰고 기존 원문 입력으로 RFP Agent를 실행한다.

R2 후보 검색 상태가 `FOUND`이면 `r2_matching` 노드로, `EMPTY`·`FAILED`·`NOT_RUN`이면 `bid_results` 노드로 이동한다. 현재 두 노드는 같은 `match_candidates()`를 호출한다. 이 함수는 양쪽 모두 대상 공고일 이전 개찰결과를 독립 조회한다. 후보가 없는 경로에서는 빈 후보 목록을 전달해 매칭 Agent를 생략한다. `FOUND`여도 R2 후보에 연결할 개찰결과가 없으면 매칭 Agent를 생략할 수 있다. 양쪽 경로는 `r2_references`를 거쳐 적합도 서브그래프로 이어지며, 검색 실패만으로 전체 분석이 실패하지는 않는다.

## 4. 의존성·검색 설정·데이터 경로

- `FlowDeps`는 현재 [`GraphBidReviewAgent._run()`](../../workflow/service.py)의 구성값을 재사용한다. 서버의 [`get_agent()`](../../app/services/agent_runtime.py)는 `G2BDocumentSource`를 넘겨 `create_agent()`를 호출한다. [`agent.sources.bid_results`](../../agent/sources/bid_results.py)는 전달된 개찰결과 행을 공급자에 담는다.
- 현재 [`agent.config`](../../agent/config.py)는 `BID_RESULTS_XLSX`와 `BID_RESULTS_CSV`를 읽는다. [`GraphBidReviewAgent`](../../workflow/service.py)는 `bid_source`를 명시적으로 받지 않은 경우 XLSX 경로가 설정되어 있으면 `load_bid_results(xlsx, csv_paths)`로 행을 불러와 `FixtureBidResultSource`를 구성한다. XLSX 경로가 없으면 빈 결과 공급자를 구성하므로 CSV 경로만 설정한 경우에는 이 경로에서 CSV를 로드하지 않는다. `match_candidates()`는 구성된 공급자의 `search(before=대상 게시일)`로 독립 개찰 조회를 수행한다. 2026-12-02 기준 커밋 `8e5b624`에서는 두 환경변수를 참조하지 않았다는 내용은 당시 기록으로만 취급한다.
- `reference_path`는 R3 선례 참고 JSON의 실제 경로로 `build_graph(deps)`에 명시 전달한다. `r2_reference_path`는 선정된 R2 공고의 검수 분야 참고 JSON 경로다. 활성 RAG 설정의 `reference_file`을 그래프가 자동 주입하지 않는다. 경로를 생략하고 선정 공고가 있으면 해당 참고 조회를 `FAILED`로 기록한 뒤 적합도 분석을 계속한다. 실제 배포 경로는 코드만으로 확정할 수 없다.
- [`rag.paths`](../../rag/paths.py)는 `RAG_DATA_ROOT`를 우선 사용하고, 없으면 `RAG_CHROMA_PATH`의 부모를 데이터 루트로 사용한다. [`rag.common.config`](../../rag/common/config.py)의 Chroma 경로는 `RAG_CHROMA_PATH` 또는 Windows `%LOCALAPPDATA%\lg-bid-rag\chroma`다. Windows Chroma 경로에는 영문 경로가 필요하다. 임베딩은 `OPENAI_API_KEY`를 환경 변수에서 읽는다. `AGENT_DATA_DIR`(기본 저장소 `data/`) 아래 자격·기준표·회사·`leak_fields.csv`를 [`agent.config`](../../agent/config.py)가 지정한다.
- R2는 최근 팀 협의에서 가중 Hybrid(vector:BM25 **1:2**)를 기본 검색 방식으로 확정했다. 코드의 `r2_search_defaults()`도 활성 설정이 없으면 `hybrid_weighted` 1:2를 반환하고, 활성 설정이 있으면 그 선택을 따른다. 레거시 R2 `vector` 활성 설정이면 `vector`를 유지한다. R2 후보 호출은 `top_k=5`, 본체 기본 `agency_limit=5`, `pool_size=20`을 유지한다.
- R3의 `r3_search_defaults()`도 활성 설정이 없으면 `hybrid_weighted` 1:2를 반환한다. 활성 가중 설정은 그 가중치를 사용하고, 레거시 R3 설정은 `hybrid` 1:1로 처리한다. R2·R3 검색 함수는 `method=None`일 때 각 기본값 함수를 참조한다. LangGraph는 검색 방식이나 가중치를 별도로 지정하지 않으므로 실제 검색 방식은 활성 설정에 따라 달라질 수 있다.
- 그래프의 `_filters()`는 기존 [`target_filters()`](../../agent/knowledge/leakage.py)에 `mode`, `bid_no`, `posted_at`을 넘긴다. 평가 모드는 날짜·동일 사업군 누출 방지, 운영 모드는 날짜 조건을 적용한다. 사업군은 `leak_fields.csv`에서 읽으며, 대상 누락 시 경고와 `미등록:<bid_no>`가 설정된다. R2 기관은 별도 `agency=request.notice.demand_org or request.notice.org`(수요기관 우선, R2 색인 `agency`가 수요기관이라서)로 넘긴다. R2 질의는 `RfpSummary.scope.text`만 사용한다. 공백 또는 `기재 없음`이면 대체 검색 없이 `NOT_RUN`·`no_usable_task_scope`를 기록한다.

## 5. 결과 및 오류 처리

`graph.stream(initial_state, stream_mode="values")` 정상 종료 → 마지막 State의 `to_review_state(last)` → 기존 `AgentService._result(request_id, review_state, started, None)` → `AnalysisResult` → 서버의 [`run_and_store()`](../../app/services/agent_runtime.py)가 상태와 결과를 저장한다. `DONE`은 적합도·질문·점수/요약, `EARLY_EXIT`은 자격 사유와 제외 의견, `WAITING_HUMAN`은 확인 사유와 보류 의견을 기존 `_result()`가 조립한다. 검색 단계의 `FAILED`·`FALLBACK`이 있어도 분석이 끝나면 전체 `DONE`일 수 있다. `bid_result_queried`는 기존 `Meta.bid_result_queried_at` 계산에 전달된다.

노드 실패 시 `WorkflowNodeError.stage`와 `.cause`를 확인한다. 서비스는 예외를 던지지 않고 원인 예외를 `_error_for(cause, stage)`에 전달해 `BidResultError`, timeout, LLM 오류 등의 기존 분류를 유지한다. 마지막 State에 `status=FAILED`, 실패 단계, `AgentError`를 넣어 `to_review_state()`로 변환한 뒤 `_result(..., error)`로 `FAILED`를 반환한다. 이때 이미 완료된 자격·RFP 분석 결과는 마지막 State에서 보존한다. `WorkflowNodeError`가 아닌 예외는 마지막 State의 단계(없으면 진입 단계)로 분류한다. `build_initial_state()` 호출 전의 입력 검증과 `_invalid()` 반환은 `resume()`·`reanalyze()`에서 유지한다.

`retrieval_status`는 `WorkflowState`에서 검색별 `FOUND`·`EMPTY`·`FAILED`·`FALLBACK`·`NOT_RUN`과 시도 횟수·사유를 기록한다. [`to_review_state()`](../../workflow/result_adapter.py)와 기존 `AnalysisResult`에는 이 필드가 없어 최종 응답·저장까지 자동 전달되지 않는다. R2 정상 0건, 검색 실패, 검색 후 최종 매칭 0건을 최종 응답 필드만으로 확실히 구분할 수 없다.

## 6. 서버 연동 및 추가 확인 사항

### 6-1. 서버 연동 작업

- 기존 `analyze()`·`resume()`·`reanalyze()`의 입력 검증, 담당자 판단 및 메모, 진행 callback, `_result()` 및 서버 저장 구조를 유지하면서 LangGraph 실행 경로로 전환한다. 기존 HITL의 `hold`·`exclude` 처리 정책은 유지한다.
- 기존 역할 분담에 따라 LangGraph 내부 분기·재개 및 단계별 진입 구조는 수현, 서버 실행 경로 전환 및 API 연결은 유진님이 담당한다.
- **2026-12-03 전환 완료**: `AgentService._run`이 `BidReviewFlow.kickoff` 대신 `build_graph(deps)`를 `stream`으로 실행한다(실패해도 마지막 State로 FAILED 결과에 끝난 단계를 담음). 노드 오류는 `WorkflowNodeError.cause`로 기존 오류 분류. 참고 JSON 경로는 환경변수 `R3_REFERENCE_PATH`(필수, 없으면 FAILED)·`R2_REFERENCE_PATH`로 넣는다. CrewAI Flow는 삭제했다.
  - `R3_REFERENCE_PATH`: 활성 R3 문서 판(`documents_sha256`)에 묶인 검토 완료 참고 JSON(12-03 기준 데이터 담당 `R3_판단선례_검토완료_20261203.xlsx` 반영본, 72건 approved). `R2_REFERENCE_PATH`: R2·R3 담당 공식본 `r2_field_references_v4_106_rebound_20261201.json`(17건 approved, `known_at` 미확인 → 평가 모드에서는 누출 방지로 빠지고 운영 모드에서는 날짜 미확인 표시). 측정용 사본(`*_measure_*`, `known_at` 가정)은 서버에 쓰지 않는다.
  - 두 확정본은 저장소 `data/rag_references/`에 고정한다(12-03). `.env`에는 저장소 루트 기준 상대경로를 넣고, `agent/config.py`가 루트 기준으로 풀어 실행 위치와 무관하다. RAG 문서 판이 바뀌면 다시 만들어 교체한다.
  - 12-03 실제 실행 확인(OpenAI·로컬 RAG, 평가 모드 5건): DONE·EARLY_EXIT·WAITING_HUMAN 각 경로, 담당자 재개(ELIGIBLE → RFP 색인 → R2 → 적합도), 적합도 재분석(R2 경로만)이 모두 끝까지 돌았고 검색 단계는 전부 FOUND.

### 6-2. 연동 시 확인 및 협의 사항

- **검색 상태 전달:** 기존 검색 실패 표시 정책을 유지하기 위해 `WorkflowState.retrieval_status`를 최종 분석 결과에 전달하고 저장·표시하는 방식을 협의한다.
- **오류 반환 계약 (완료):** `WorkflowNodeError`의 실패 단계와 원인 예외를 기존 서비스의 오류 분류 및 `FAILED` 결과 반환에 연결했다. 실행 중 실패하면 마지막 State에 완료된 단계 결과를 보존한다.
- **데이터 및 검색 환경:** R2·R3 참고 파일 경로는 6-1의 확정본으로 연결했고, 개찰 데이터 공급자는 `BID_RESULTS_XLSX`·`BID_RESULTS_CSV` 설정을 읽는다. 실제 검색과 데이터 적용 확인 기록은 6-1에 둔다.

- **동시 요청 위험 (12-03 최종 측정 중 발견, 12-03 처리):** 서버는 분석을 스레드(`asyncio.to_thread`)에서 돌린다. 같은 Chroma 경로의 첫 초기화가 여러 스레드에서 겹치면 "Could not connect to tenant default_tenant", `RustBindingsAPI ... bindings`, `KeyError: <chroma 경로>`로 실패한 기록이 있다. R1 색인 또는 자격 검색이 실패하면 R1 자격 검색 상태는 `FALLBACK`(원본 방식)이 되고 R1 근거가 없어 R3는 `NOT_RUN`(선례 없음)이 된다. R1 근거는 확보했으나 R3 검색 자체가 실패한 경우에는 R3가 `FAILED`(선례 없음)로 기록된다. 두 경우 모두 자격 판정은 시트 사례로 대체하지 않고 선례 없이 진행한다. 현재 R1 색인·검색과 R3는 `rag.common.chroma_client`로 같은 경로 클라이언트를 재사용하고, 서버 `lifespan`에서 요청 전에 한 번 연다. 측정 도구도 스레드 전에 Chroma를 한 번 연 뒤 6스레드 동시 열기를 확인했다.

### 6-3. 통합 검증

서버 연동 검증 항목과 기록은 다음과 같다.

- **확인:** 6-1의 12-03 실제 실행에서 R2·R3 검색과 참고 파일 적용, 최초 분석의 DONE·EARLY_EXIT·WAITING_HUMAN, HITL 1 재개, 적합도 재분석 경로를 확인했다. 기존 결과 반환·서버 저장 경로는 연결되어 있다.
- **추가 확인:** 자격·RFP 단계부터의 재분석과 실제 검색 실패·노드 오류 상황에서의 서버 반환 정책을 계속 검증한다.

2026-12-02 기준 Workflow 회귀 테스트 196개가 통과했다. 이후 실제 검색과 서버 실행 확인은 6-1에 기록했다. 2026-12-04 `1126008`에서 R2 검색 상태별 AgentService 테스트 3개를 추가해 모두 통과했다. 전체 회귀 테스트는 839개 통과, 실패 0개였으며 실제 OpenAI 테스트 5개는 기본 설정에 따라 제외했다.
