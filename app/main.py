import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from rag.common import chroma_client, chroma_path

from app.api_tags import OPENAPI_TAGS
from app.routers import analysis, batch, decision, system
from app.services.result_store import init_result_store

# --------------------------------
# 로그 설정
#
# uvicorn은 자기 로거만 설정하므로
# app·agent 로거가 콘솔에 보이도록 설정한다.
# LOG_LEVEL=DEBUG이면 점수 상세 JSON까지 출력
# --------------------------------

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.WARNING,
)

for _logger_name in ("app", "agent"):
    logging.getLogger(_logger_name).setLevel(
        os.getenv("LOG_LEVEL", "INFO").upper()
    )

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 분석은 스레드에서 돈다. chromadb는 같은 경로의 첫 초기화가 스레드끼리 겹치면 실패해
    # R1·R3가 RAG 없이 진행되므로, 요청을 받기 전에 한 번 열어 둔다(서버 연동 가이드 6-2)
    try:
        chroma_client(chroma_path("R1"))
    except Exception as exc:  # noqa: BLE001 RAG 설정이 없는 개발 환경에서도 서버는 뜬다
        logging.getLogger("app").warning("Chroma 미리 열기 실패, 분석 요청 때 다시 연다: %s", exc)
    yield


app = FastAPI(
    lifespan=lifespan,
    openapi_tags=OPENAPI_TAGS,
    title="LG CNS Bid Review Backend - Starter",
    version="0.2.0",
    description=(
        "나라장터 공고 수집·화면값 조회·"
        "규칙 기반 필터링과 에이전트(LangGraph) 1차 검토를 수행하는 FastAPI 서버"
    ),
)

init_result_store()


app.include_router(system.router)
app.include_router(analysis.router)
app.include_router(batch.router)
app.include_router(decision.router)
