# lg-bid-rag
입찰 검토 프로젝트 RAG 개발

## 실행 환경

```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest        # llm 테스트는 pytest.ini에서 기본 제외
```

- requirements 주석은 한글 Windows(cp949)에서 pip가 깨지지 않게 영어로 쓴다.
- chromadb는 평가 색인과 맞추려고 1.5.9로 고정한다(1.1.1에서는 1.5.9로 만든 색인이 열리지 않는다).
- pypdf는 평가 색인과 PDF 글자를 맞추려고 7.1.1로 고정한다.
- OpenAI 키는 환경변수 `OPENAI_API_KEY`로만 넣는다. `.env`는 커밋하지 않는다.
- 제안요청정보 수집을 켤 때만: `python -m playwright install chromium`

### 제안요청정보 수집 (선택)

- 켜는 설정: 환경변수 `INCLUDE_RFP_INFO=1` (수집과 분석 입력에 함께 적용. 꺼져 있으면 수집도 하지 않는다)
- 명령 예시: `.venv\Scripts\python.exe -m app.services.rfp_info --bid R26BK01407824` 또는 `--begin 202611010000 --end 202611072359` (규칙 필터를 통과했고 첨부에 제안요청서가 없는 공고만 받는다)
- 결과 위치: `data/rfp_info/{공고번호}/000/{파일}`과 `data/rfp_info/{공고번호}/fetch_rfp_result.csv` (환경변수 `RFP_INFO_DIR`로 바꿀 수 있음)
- `app/services/fetch_rfp.py`는 관호 님이 만든 수집기를 그대로 옮긴 것이다.

## 확장: 적합도 배점 갱신

- 무엇: 새 응찰 기록(LG 응찰 / 다른 대기업만 응찰)으로 A 적합도 배점을 다시 계산해 버전(`data/score_versions/v*.json`)으로 저장한다. 기준 판정은 운영 `agent/flow/criteria_rules.py`를 그대로 쓴다.
- 흐름(`score_update/graph.py`, LangGraph): 라벨 → 금액·세부품명 채우기(나라장터 API, 캐시) → 사례 수 확인 → 배점(반감기 12개월, Laplace, ±5 제한) → 백테스트(AUC) → 나빠지면 rejected / 변화가 크면 승인 대기 / 나머지 approved.
- 실행: `G2B_API_KEY`를 환경변수로 두고 `build_graph(fetch=fields.api_fetch(키))`로 돌린다. 버전 선택은 `versions.select_version(mode, 게시일)`(평가 모드는 게시일 이전 승인 버전만).
- 등급 경계는 학습하지 않는다: v0 경계가 v0 A 만점에서 차지하는 비율 × 새 A 만점.
- 판정 기준값 0.02(AUC 허용 하락)와 10점(배점 변화 합계, 넘으면 승인 대기)은 정한 값이며 바꿀 수 있다(`score_update/graph.py`의 `WORSE_TOLERANCE`·`BIG_CHANGE` 또는 params). 버전 JSON의 `decision_params`에도 적는다.
- 운영 적합도 등급(`agent/flow/score.py`, A+B+C)에는 아직 연결하지 않았다. 설명: `docs/ext/적합도_배점_갱신.md`
