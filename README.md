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
