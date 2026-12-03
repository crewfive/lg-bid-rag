"""에이전트 모듈 설정. .env 또는 환경변수에서 읽는다."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
# OpenTelemetry(chromadb 의존성) 추적 내보내기 끔 (외부 전송 없이 로컬에서만 실행)
os.environ.setdefault("OTEL_SDK_DISABLED", "true")


def _data_dir() -> Path:
    """자격확인·기준표·등록업종 자료 폴더. API 서버와 같은 data/를 쓴다."""
    return Path(os.getenv("AGENT_DATA_DIR", ROOT / "data"))


def _repo_path(name: str) -> str | None:
    """환경변수 경로. 상대경로는 실행 위치가 아니라 저장소 루트 기준(절대경로는 그대로)."""
    return str(ROOT / p) if (p := os.getenv(name)) else None


@dataclass(frozen=True)
class Settings:
    model: str = field(default_factory=lambda: os.getenv("MODEL", "gpt-4o-mini"))
    llm_timeout: int = field(default_factory=lambda: int(os.getenv("LLM_TIMEOUT", "120")))
    use_mock: bool = field(default_factory=lambda: os.getenv("AGENT_MOCK", "0") == "1")
    rework_limit: int = 1
    # 제안요청정보 파일(file_id="rfp_info", API 첨부가 아님)을 분석 문서에 넣을지. 기본 끔 (2026-11-29)
    include_rfp_info: bool = field(default_factory=lambda: os.getenv("INCLUDE_RFP_INFO", "0") == "1")
    # Agent 문서 검색 도구가 R1 하이브리드 검색을 쓸지. 기본 끔: 색인이 없는 Flow 경로에서 매번 대체 로그가 나지 않게 (2026-11-29)
    r1_tool_search: bool = field(default_factory=lambda: os.getenv("R1_TOOL_SEARCH", "0") == "1")
    eligibility_xlsx: Path = field(default_factory=lambda: _data_dir() / "자격확인_2026.xlsx")
    criteria_xlsx: Path = field(default_factory=lambda: _data_dir() / "기준표_2026.xlsx")
    company_csv: Path = field(default_factory=lambda: _data_dir() / "company_industries_lgcns.csv")
    leak_fields_csv: Path = field(default_factory=lambda: _data_dir() / "leak_fields.csv")  # 누출 방지 칸(공통필드)
    # BID_RESULTS_CSV는 os.pathsep로 여러 개를 받는다
    bid_results_xlsx: Path | None = field(default_factory=lambda: Path(p) if (p := os.getenv("BID_RESULTS_XLSX")) else None)
    bid_results_csv: list[Path] = field(default_factory=lambda: [
        Path(p) for p in os.getenv("BID_RESULTS_CSV", "").split(os.pathsep) if p])
    # 그래프 검색 노드의 참고 JSON(검수 통과한 선례·분야 값). R3는 필수, R2는 선정 공고 참고 조회 때만
    r3_reference_path: str | None = field(default_factory=lambda: _repo_path("R3_REFERENCE_PATH"))
    r2_reference_path: str | None = field(default_factory=lambda: _repo_path("R2_REFERENCE_PATH"))


def get_settings() -> Settings:
    return Settings()
