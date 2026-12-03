# rag/common — 공용 RAG 모듈

R1·R2·R3가 함께 쓰는 코드입니다. 누출 방지 규칙·예외 형식·저장 위치가 R마다 달라지지 않도록 각자 다시 만들지 말고 여기서 가져다 쓰세요.
표준 라이브러리만 씁니다(`openai`는 `make_embedding_client()` 안에서만 import). 검색 함수 본체 `retrieve`는 각 R에서 만듭니다.

```python
from rag.common import (
    prepare_leak_metadata, validate_filters, build_where, build_predicate, date_unverified,
    RetrievalError, from_exception, chroma_client, chroma_path, make_embedding_client, rrf,
    EMBEDDING_MODEL, RRF_K, detect_format,
)
```

## 1. 색인할 때: `prepare_leak_metadata`

모든 검색 대상 문서의 metadata에 누출 방지 필드를 합칩니다.

```python
meta = {"bid_no": "R26BK...", "bid_ord": "000", **prepare_leak_metadata(posted_at, known_at, business_group_id)}
```

- 날짜는 `"2026-04-28"`, `"20260428"`, `20260428` 모두 받고 `int` YYYYMMDD로 바꿉니다. 형식이 틀리면 `ValueError`.
- 값이 없으면 지어내지 않습니다. 날짜는 `0`, `business_group_id`는 `""`로 채우고 `leak_fields_missing=True`를 넣습니다. `known_at`이 없으면 `known_at_missing=True`.
- 평가 모드에서 빠지는 자료(`leak_fields_missing=True`) 목록은 각 R에서 남겨 주세요.

## 2. 검색할 때: `validate_filters` → `build_where` / `build_predicate`

`filters` 공통 키: `mode`(`"EVALUATION"`/`"OPERATION"`), `target_posted_at`(int YYYYMMDD), `target_business_group_id`(str, 평가 모드 필수).
R 전용 키는 `extra`로 넘깁니다(같음 조건).

```python
validate_filters(filters, source="R2")                 # 어기면 RetrievalError(invalid_filter)
extra = {"bid_no": bid_no, "bid_ord": "000"}           # R1 예시. R2·R3는 필요한 키만
where = build_where(filters, extra, source="R2")       # Chroma: collection.query(..., where=where)
keep = build_predicate(filters, extra, source="R2")    # BM25: 점수 매기기 전에 후보를 거름
candidates = [d for d in docs if keep(d["metadata"])]
```

| 모드 | 조건 |
|---|---|
| 공통 | `known_at < target_posted_at` |
| EVALUATION | + `leak_fields_missing == False`, `business_group_id != target_business_group_id` |
| OPERATION | 날짜 조건만. 날짜 없는 자료는 `known_at=0`이라 통과 |

- 두 함수는 같은 규칙에서 만들어지므로 Chroma와 BM25가 같은 자료를 거릅니다. 검색 결과를 나중에 거르지 마세요.
- 운영 모드 결과에는 `date_unverified(metadata)`가 `True`인 항목에 "날짜 미확인"을 표시하세요.

## 3. 실패 처리: `from_exception`, `to_state`

검색 함수는 실패하면 `RetrievalError`를 raise합니다. 빈 리스트는 "정상 검색, 0건"만 뜻합니다. 검색 함수 안에서는 재시도하지 않습니다(그래프 노드가 `retryable=True`일 때 1회).

```python
try:
    ...  # 임베딩, Chroma 조회
except RetrievalError:
    raise
except Exception as e:
    raise from_exception(e, source="R2") from e
```

| reason | retryable | 예 |
|---|---|---|
| `timeout` | True | 임베딩·저장소 응답 시간 초과 |
| `rate_limit` | True | OpenAI 429 |
| `server_error` | True | OpenAI 5xx, 연결 끊김 |
| `invalid_filter` | False | 필터 값·형식 오류 |
| `config_error` | False | 컬렉션 없음, API 키 없음·인증 실패, 한글 Chroma 경로 |
| `unknown` | False | 그 밖 |

그래프 상태에는 예외 객체 대신 `err.to_state()`를 넣습니다(`cause`가 `"예외종류: 메시지"` 문자열이라 직렬화됩니다).

## 4. 설정

- `chroma_path(source)`: 환경변수 `RAG_CHROMA_PATH`, 없으면 Windows `%LOCALAPPDATA%\lg-bid-rag\chroma`, 그 밖에는 `~/.lg-bid-rag/chroma`. 폴더는 만들지 않습니다. 경로에 한글 등 ASCII가 아닌 글자가 있으면 `config_error`(hnswlib가 한글 경로에 색인을 제대로 쓰지 못함). 레포 안에 두지 마세요.
- `chroma_client(path)`: 같은 경로의 Chroma 클라이언트를 하나만 만들어 재사용합니다. chromadb는 같은 경로의 첫 초기화가 여러 스레드에서 겹치면 실패하므로, 서버는 시작할 때(`lifespan`) 한 번 열고, **서버 밖에서 여러 스레드로 쓸 때도 스레드를 띄우기 전에 한 번 엽니다**(`chroma_client(chroma_path("R1"))`).
- `make_embedding_client()`: `openai.OpenAI(max_retries=0)`. 키는 환경변수 `OPENAI_API_KEY`에서만 읽습니다. 모델은 `EMBEDDING_MODEL`(`text-embedding-3-small`).
- `rrf(rank_lists, k=RRF_K)`: id 순위 목록 여러 개(예: 벡터, BM25)를 합쳐 `[(id, score), ...]`를 점수 내림차순으로 돌려줍니다. 검색 방식이 하나면 쓰지 않아도 됩니다.
- `detect_format(path)`: 첫 바이트로 `"hwp"`/`"hwpx"`/`"pdf"`/`"zip"`/`"unknown"` 판별. 판별이 안 되면 확장자로.

## 테스트

```
python -m pytest tests/rag/common
```
테스트는 OpenAI·Chroma를 호출하지 않습니다.
