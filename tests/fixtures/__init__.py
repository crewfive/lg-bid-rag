"""테스트 전용 fixture. 더미 공고(AnalyzeRequest)와 더미 첨부 문서를 제공한다.

운영 코드는 이 폴더를 import하지 않는다.
공고는 나라장터 공고 API → 서버 수집·정형화를 거쳐 들어온 AnalyzeRequest라고 가정한다.
"""

from __future__ import annotations

import json
from pathlib import Path

from agent.sources.documents import Page, ParsedDocument, classify_kind
from contracts.schemas import AnalyzeRequest, Attachment, ParseStatus

ROOT = Path(__file__).parent
NOTICES = ROOT / "notices"
BID_RESULTS = ROOT / "bid_results.json"  # 예전 dummy_data 더미 개찰결과 44건(기준표 '경과' 칸으로 만듦). 테스트 전용


def list_fixtures() -> list[str]:
    return sorted(p.stem for p in NOTICES.glob("*.json"))


def load_fixture_request(fixture_id: str) -> AnalyzeRequest:
    path = NOTICES / f"{fixture_id}.json"
    if not path.exists():
        raise KeyError(fixture_id)
    return AnalyzeRequest.model_validate(json.loads(path.read_text(encoding="utf-8")))


class FixtureDocumentSource:
    """url = fixture://documents/<name>.json → 쪽별 텍스트, fixture://fail/<…> → 파싱 실패."""

    def __init__(self, root: Path | None = None):
        self.root = root or ROOT

    def fetch(self, attachment: Attachment) -> ParsedDocument:
        base = dict(
            file_id=attachment.file_id,
            file_name=attachment.file_name,
            kind=classify_kind(attachment.file_name),
        )
        url = attachment.url
        if url.startswith("fixture://fail/"):
            return ParsedDocument(
                **base, parse_status=ParseStatus.FAILED, fail_reason="지원하지 않는 HWP 버전"
            )
        path = self.root / url.removeprefix("fixture://")
        if not url.startswith("fixture://") or not path.exists():
            return ParsedDocument(**base, parse_status=ParseStatus.FAILED, fail_reason="다운로드 실패")
        data = json.loads(path.read_text(encoding="utf-8"))
        return ParsedDocument(
            **base,
            parse_status=ParseStatus.SUCCESS,
            pages=[Page(page=i + 1, text=t) for i, t in enumerate(data["pages"])],
        )
