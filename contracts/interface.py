"""API 서버가 호출하는 에이전트 모듈 진입점 (에이전트인터페이스_v1.md 2장).

구현체 생성은 workflow.factory.create_agent()가 맡는다. 이 파일은 계약(추상 클래스)만 둔다.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Awaitable, Callable

from contracts.schemas import (
    AnalysisResult,
    AnalyzeRequest,
    ProgressEvent,
    ReanalyzeRequest,
    ResumeRequest,
)

ProgressListener = Callable[[ProgressEvent], Awaitable[None]]
"""단계가 바뀔 때마다 호출됨. 화면의 '단계 · 상태' 컬럼 갱신용."""


class BidReviewAgent(ABC):
    @abstractmethod
    async def analyze(
        self, request: AnalyzeRequest, on_progress: ProgressListener | None = None
    ) -> AnalysisResult:
        """신규 공고 (또는 제외 목록에서 복구된 공고)를 자격 확인부터 분석한다."""

    @abstractmethod
    async def resume(
        self, request: ResumeRequest, on_progress: ProgressListener | None = None
    ) -> AnalysisResult:
        """자격 확인에서 멈춘 공고(WAITING_HUMAN)를 담당자 판정을 반영해 이어서 분석한다."""

    @abstractmethod
    async def reanalyze(
        self, request: ReanalyzeRequest, on_progress: ProgressListener | None = None
    ) -> AnalysisResult:
        """담당자가 '재분석 요청'한 공고를 지정 단계부터 다시 분석한다."""
