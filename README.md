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
