"""에이전트 구현체 주입과 백그라운드 실행.

분석 1건은 수 분 걸리므로 요청 핸들러에서 기다리지 않고
BackgroundTasks로 실행한 뒤 결과를 result_store에 저장한다 (인터페이스 v1 2장).
"""

import logging
import time
from functools import lru_cache
from typing import Awaitable, Callable

from contracts.interface import BidReviewAgent, ProgressListener
from contracts.schemas import AnalysisResult, ProgressEvent

from workflow.factory import create_agent

from app.services.agent_bridge import WORKFLOW_STATUS
from app.services.agent_sources import G2BDocumentSource
from app.services.result_store import update_agent_result_fields

log = logging.getLogger(__name__)

AgentCall = Callable[[ProgressListener], Awaitable[AnalysisResult]]


@lru_cache(maxsize=1)
def get_agent() -> BidReviewAgent:
    """
    FastAPI Depends()로 주입한다.
    테스트에서는 app.dependency_overrides로 바꾼다.

    AGENT_MOCK=1이면 LLM 없이 고정 결과를 주는 Mock.
    개찰결과는 아직 OpenAPI 연동 전이라 fixture를 쓴다.
    """

    return create_agent(
        doc_source=G2BDocumentSource(),
    )


async def run_and_store(
    result_key: str,
    call: AgentCall,
) -> None:
    """
    에이전트를 실행하고
    진행 단계·최종 결과를 저장한다.
    """

    async def on_progress(
        event: ProgressEvent,
    ) -> None:

        log.info(
            "[%s] 진행: %s (%s)",
            result_key,
            event.message,
            event.stage.value,
        )

        update_agent_result_fields(
            result_key,
            progress=event.model_dump(mode="json"),
        )

    started = time.monotonic()
    log.info("[%s] 에이전트 백그라운드 실행 시작", result_key)

    try:
        result = await call(on_progress)

    except Exception as e:
        # 에이전트는 예외 대신 FAILED를 돌려주기로 했지만
        # 계약 밖의 오류도 저장해서 화면에서 보이게 한다.
        log.exception("agent call failed: %s", result_key)

        update_agent_result_fields(
            result_key,
            workflow_status="failed",
            progress=None,
            error=f"{type(e).__name__}: {e}",
        )
        return

    update_agent_result_fields(
        result_key,
        result=result.model_dump(mode="json"),
        workflow_status=WORKFLOW_STATUS[result.status],
        progress=None,
        error=None,
    )

    log.info(
        "[%s] 에이전트 실행 완료·저장 status=%s workflow_status=%s %.1f초",
        result_key,
        result.status.value,
        WORKFLOW_STATUS[result.status],
        time.monotonic() - started,
    )
