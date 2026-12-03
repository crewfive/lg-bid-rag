# app/ 구조: 현재와 정리안

기준 시점: 2026-11-26, `main` `0e64b6c`(lg-bid-automation 복사본).

> **2026-12-04 반영**: 엔드포인트를 URL 앞부분별 라우터로 나눴다(`routers/system.py`·`analysis.py`·`batch.py`·`decision.py`, `APIRouter(prefix, tags)`). `main.py`는 로그 설정·`lifespan`·라우터 연결만 한다. 화면이 쓰지 않는 `/dev` 8개·`/test` 6개·`/batch/pipeline/real/agent-input`을 지웠고, 그것만 쓰던 `services/agent_payload.py`·`case_filter.py`·`case_repository.py`도 지웠다. 남은 URL은 그대로다. `config.py`(BaseSettings)·`dependencies.py`는 만들지 않았다. 환경변수 두 개와 `get_agent` 위치 때문에 의존성을 늘리고 import 경로를 바꿀 이유가 작아서다. 아래 1장은 기록이다.

- 1장은 현재 구조, 2장은 FastAPI 공식 문서 기준 정리안이다.
- 정리안은 제안이다. `app/`을 어디까지 남길지는 서버 담당이 정해지지 않아 아직 미정이다.
- 이번 Agent runner 전환(CrewAI → LangChain)은 `app/`을 건드리지 않는다. `agent/`·`rag/`·`ui/`는 `app`을 import하지 않고, `app`이 에이전트를 만나는 곳은 `services/agent_runtime.py`의 `create_agent()` 한 군데다.

## 1. 현재 구조

`app/` 전체 9,813줄. 이 중 `fastapi`를 import하는 파일은 `main.py`와 `routers/agent_workflow.py` 둘뿐이고, 나머지는 서버가 쓰는 업무 로직이다.

```
app/
├── __init__.py
├── main.py                  # 1572줄. FastAPI() 생성 + 엔드포인트 24개 + 로그 설정 + init_result_store()
├── api_tags.py              # Swagger 태그 6개(MVP, 자동수집, 분석후결정, 단계별확인, 테스트, 시스템)
├── schemas.py               # 요청·응답 모델(Notice, PreparedNotice, HumanReviewRequest, FinalDecisionRequest 등)
├── routers/
│   ├── __init__.py
│   └── agent_workflow.py    # 613줄. 에이전트 분석 API 5개. APIRouter() 에 prefix·tags 없음
└── services/
    ├── __init__.py
    │   # 에이전트 연결
    ├── agent_runtime.py     # get_agent()(Depends 대상), run_and_store()(BackgroundTasks 실행)
    ├── agent_bridge.py      # PreparedNotice → AnalyzeRequest 변환
    ├── agent_payload.py     # 에이전트 입력 묶음 조립
    ├── agent_sources.py     # G2BDocumentSource: 첨부 문서 공급자
    ├── result_store.py      # 분석 결과·담당자 확인·최종 결정 저장
    │   # 공고 수집·필터
    ├── collector.py         # 나라장터 공고 수집(mock/real), 정규화. G2B_API_KEY를 os.getenv로 읽음
    ├── pipeline.py          # prepare_notice / prepare_real_notice
    ├── rules.py             # IT 여부, 사전 필터, 화면 필터
    ├── screen.py            # 화면 필드 조회
    ├── industry.py          # 입찰 업종 제한 조회·비교. G2B_API_KEY를 os.getenv로 읽음
    ├── company_industry.py  # 회사 보유 업종
    │   # 이력·문서
    ├── history.py           # 이전 공고·사업 계보 추적
    ├── document_history.py  # 문서 버전 찾기
    ├── document_reader.py   # PDF·hwp 다운로드와 읽기, 인용 검증. R1 문서 3-12의 "서버 공용 코드"
    │   # 참고 사례
    ├── case_repository.py   # 1535줄. 엑셀 자격·적합도 사례 로드
    └── case_filter.py       # 참고 사례 필터
```

### 1-1. 엔드포인트 위치

경로 앞부분과 태그는 1:1로 맞춰져 있다(`api_tags.py`). 하지만 파일은 기능별로 나뉘어 있지 않다. 같은 `/decision` 묶음이 `main.py`와 `agent_workflow.py`에 흩어져 있다.

| 경로 앞부분 | 태그 | 개수 | 지금 위치 |
| --- | --- | --- | --- |
| `/`, `/health` | 시스템 | 2 | `main.py` |
| `/analysis` | MVP | 4 | `routers/agent_workflow.py` |
| `/decision` | 분석후결정 | 2 | `main.py`(`POST /decision/notices/{bid_no}`), `agent_workflow.py`(`.../reanalyze`) |
| `/batch` | 자동수집 | 7 | `main.py` |
| `/dev` | 단계별확인 | 8 | `main.py` |
| `/test` | 테스트 | 6 | `main.py` |

### 1-2. 공식 문서와 다른 점

| 지금 | 공식 문서 | 근거 |
| --- | --- | --- |
| `main.py`에 엔드포인트 24개와 본문 로직이 같이 있다(평균 약 60줄) | `main.py`는 앱 생성과 `include_router`만 하고 "quite simple"하게 둔다 | [Bigger Applications](https://fastapi.tiangolo.com/tutorial/bigger-applications/) |
| `APIRouter()`에 `prefix`·`tags`가 없어 엔드포인트마다 `tags=[...]`를 반복한다 | `APIRouter(prefix="/items", tags=["items"])`로 라우터에서 한 번 정한다 | 같은 문서 |
| `get_agent` 같은 공용 의존성이 `services/agent_runtime.py`에 있다 | 공용 의존성은 `dependencies.py`에 둔다 | 같은 문서 |
| `G2B_API_KEY`, `LOG_LEVEL`을 파일마다 `load_dotenv()` + `os.getenv`로 읽는다 | `config.py`의 `BaseSettings` + `@lru_cache get_settings()` + `Depends` | [Settings and Environment Variables](https://fastapi.tiangolo.com/advanced/settings/) |
| `init_result_store()`를 import 시점에 바로 실행한다 | 시작·종료 처리는 `lifespan`에 둔다 | [Lifespan Events](https://fastapi.tiangolo.com/advanced/events/) |

## 2. 공식 문서 기준 정리안

FastAPI 공식 문서 [Bigger Applications](https://fastapi.tiangolo.com/tutorial/bigger-applications/)가 보여주는 구조는 아래와 같다.

```
app/
├── __init__.py
├── main.py
├── dependencies.py
├── routers/
│   ├── __init__.py
│   ├── items.py
│   └── users.py
└── internal/
    ├── __init__.py
    └── admin.py
```

공식 문서가 정하는 범위는 `main.py`·`dependencies.py`·`routers/`·`internal/`과 설정(`config.py`)까지다. `services/`·`schemas.py` 폴더 구성은 공식 문서에 없다. 그래서 이 두 곳은 지금 모양을 그대로 둔다.

### 2-1. 제안 구조

```
app/
├── __init__.py
├── main.py              # FastAPI(lifespan=...) 생성, 로그 설정, include_router만
├── config.py            # 신규. Settings(BaseSettings): G2B_API_KEY, LOG_LEVEL 등
├── dependencies.py      # 신규. get_settings(), get_agent()(agent_runtime에서 이동)
├── api_tags.py          # 유지. Swagger 태그 설명·순서
├── schemas.py           # 유지
├── routers/
│   ├── __init__.py
│   ├── system.py        # prefix 없음,        tags=[TAG_SYSTEM]   /, /health
│   ├── analysis.py      # prefix="/analysis", tags=[TAG_MVP]      agent_workflow.py의 4개
│   ├── decision.py      # prefix="/decision", tags=[TAG_DECISION] main 1개 + agent_workflow reanalyze 1개
│   ├── batch.py         # prefix="/batch",    tags=[TAG_BATCH]    main 7개
│   ├── dev.py           # prefix="/dev",      tags=[TAG_DEV]      main 8개
│   └── debug.py         # prefix="/test",     tags=[TAG_TEST]     main 6개 (파일명 test.py는 테스트 파일과 헷갈려 피함)
└── services/            # 유지. 파일 이동 없음
```

### 2-2. 파일별 모양

`routers/analysis.py`(공식 문서 예시 모양):

```python
from fastapi import APIRouter, BackgroundTasks, Depends

from app.api_tags import TAG_MVP
from app.dependencies import get_agent

router = APIRouter(prefix="/analysis", tags=[TAG_MVP])  # prefix 끝에 "/"를 붙이지 않는다


@router.post("/notices/{bid_no}")
def analyze_notice(bid_no: str, bg: BackgroundTasks, agent=Depends(get_agent)):
    ...
```

`config.py`·`dependencies.py`([Settings](https://fastapi.tiangolo.com/advanced/settings/) 문서 모양):

```python
# config.py
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    g2b_api_key: str | None = None
    log_level: str = "INFO"
    model_config = SettingsConfigDict(env_file=".env")

# dependencies.py
from functools import lru_cache
from app.config import Settings

@lru_cache
def get_settings() -> Settings:
    return Settings()
```

`main.py`:

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI

from app.api_tags import OPENAPI_TAGS
from app.routers import analysis, batch, debug, decision, dev, system
from app.services.result_store import init_result_store


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_result_store()
    yield


app = FastAPI(openapi_tags=OPENAPI_TAGS, lifespan=lifespan)
for r in (system, analysis, decision, batch, dev, debug):
    app.include_router(r.router)
```

### 2-3. 옮길 때 같이 바꿀 곳

- `tests/app/test_agent_workflow.py`가 `from app.routers import agent_workflow` 후 `monkeypatch.setattr(agent_workflow, "collect_real_notice_by_bid_no", ...)`처럼 라우터 모듈 안의 이름을 바꿔 끼운다. 라우터를 나누면 patch 대상 모듈을 `analysis`·`decision`으로 바꿔야 한다.
- 같은 테스트가 `from app.services.agent_runtime import get_agent` 후 `app.dependency_overrides[get_agent]`를 쓴다. `get_agent`를 옮기면 import 경로만 바꾸고, override 방식은 그대로 쓴다.
- 경로(URL)는 바뀌지 않는다. `ui/api_client.py`와 화면은 고칠 것이 없다.
- `pydantic-settings`는 새 의존성이다. requirements를 맡은 조은서님과 맞춘다.

### 2-4. 순서

1. 지금은 하지 않는다. Agent runner 전환과 회귀 테스트가 먼저다. 구조를 같이 바꾸면 결과 차이의 원인을 가릴 수 없다.
2. 서버 담당과 `app/` 유지 범위가 정해진 뒤 진행한다. `/dev`·`/test`는 남길지부터 정한다.
3. 담당자 재개 방식(ResumeRequest 재실행 vs 체크포인트)이 정해지면 `analysis.py`·`decision.py`의 재개 엔드포인트 안쪽만 바뀐다. 라우터 구조에는 영향이 없다.
