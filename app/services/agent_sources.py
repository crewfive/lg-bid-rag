"""에이전트에 주입하는 첨부 문서 공급자.

다운로드·파싱은 서버의 document_reader(pypdf, extract-hwp)를 그대로 쓰고,
결과를 에이전트의 ParsedDocument(쪽/구간별 텍스트) 형태로 바꿔 준다.
"""

import logging
import time

from contracts.schemas import Attachment, ParseStatus

from agent.sources.documents import (
    Page,
    ParsedDocument,
    classify_kind,
)

from app.services.document_reader import (
    read_document_structured,
)


log = logging.getLogger(__name__)


class G2BDocumentSource:

    def fetch(
        self,
        attachment: Attachment,
    ) -> ParsedDocument:
        """
        실패해도 예외 대신
        parse_status=FAILED를 돌려준다.
        (에이전트는 해당 문서를 '확인 불가'로 두고 진행)
        """

        base = dict(
            file_id=attachment.file_id,
            file_name=attachment.file_name,
            kind=classify_kind(
                attachment.file_name
            ),
        )

        # 다운로드 실패는
        # read_document_structured 밖에서 예외로 올라온다.
        started = time.monotonic()

        try:
            result = read_document_structured(
                attachment.url,
                attachment.file_name,
            )

        except Exception as e:
            log.warning(
                "첨부 다운로드 실패 %s %s: %s",
                attachment.file_id,
                attachment.file_name,
                e,
            )
            return ParsedDocument(
                **base,
                parse_status=ParseStatus.FAILED,
                fail_reason=f"다운로드 실패: {e}",
            )

        if not result.get("success"):
            log.warning(
                "첨부 파싱 실패 %s %s: %s",
                attachment.file_id,
                attachment.file_name,
                result.get("error"),
            )
            return ParsedDocument(
                **base,
                parse_status=ParseStatus.FAILED,
                fail_reason=(
                    result.get("error")
                    or "문서를 읽지 못했습니다."
                ),
            )

        log.info(
            "첨부 다운로드·파싱 %s %s: %s %d개, 글자 %s, %.1f초",
            attachment.file_id,
            attachment.file_name,
            result.get("location_type"),
            len(result.get("units", [])),
            result.get("text_length"),
            time.monotonic() - started,
        )

        return ParsedDocument(
            **base,
            parse_status=ParseStatus.SUCCESS,
            pages=[
                Page(
                    page=unit["unit_no"],
                    text=unit.get("text") or "",
                )
                for unit in result.get("units", [])
            ],
            # PDF는 실제 쪽, HWP는 쪽 경계를 모르면 구간
            unit=(
                "page"
                if result.get("location_type") == "page"
                else "chunk"
            ),
            # 첫 바이트로 판별한 실제 형식 (R1 청크의 PDF 줄 잇기용)
            fmt=result.get("format"),
        )
