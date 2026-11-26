from app.schemas import Notice
from app.services.collector import (
    collect_real_notice_by_bid_no,
)


def _get_files(
    notice: Notice,
) -> list[tuple[str | None, str | None]]:
    """
    Notice 객체의 첨부파일을
    (파일명, URL) 형태로 반환한다.
    """

    return [
        (
            notice.file_1_name,
            notice.file_1_url,
        ),
        (
            notice.file_2_name,
            notice.file_2_url,
        ),
        (
            notice.file_3_name,
            notice.file_3_url,
        ),
    ]


def find_document(
    notice: Notice,
    document_type: str,
) -> dict | None:
    """
    현재 공고의 첨부파일에서
    원하는 문서를 찾는다.

    document_type:
    - notice
    - rfp
    """

    if document_type == "notice":

        keywords = [
            "입찰공고",
            "공고서",
            "공고문",
        ]

    elif document_type == "rfp":

        keywords = [
            "제안요청서",
            "rfp",
            "과업지시서",
            "과업내용서",
        ]

    else:
        raise ValueError(
            "document_type은 "
            "'notice' 또는 'rfp'여야 합니다."
        )

    for name, url in _get_files(
        notice
    ):

        if not name or not url:
            continue

        lower_name = name.lower()

        for keyword in keywords:

            if keyword.lower() in lower_name:

                return {
                    "name": name,
                    "url": url,
                }

    return None


def build_notice_history(
    notice: Notice,
    max_depth: int = 5,
) -> list[Notice]:
    """
    현재 공고부터 이전 공고까지
    최대 max_depth 단계 추적한다.

    반환 순서:
    현재 → 이전 1 → 이전 2 → ...
    """

    history = [
        notice
    ]

    seen = {
        notice.bid_no
    }

    current = notice

    while (
        current.previous_bid_no
        and len(history) < max_depth
    ):

        previous = (
            collect_real_notice_by_bid_no(
                current.previous_bid_no
            )
        )

        if previous is None:
            break

        if previous.bid_no in seen:
            break

        history.append(
            previous
        )

        seen.add(
            previous.bid_no
        )

        current = previous

    return history


def resolve_document(
    notice: Notice,
    document_type: str,
) -> dict:
    """
    현재 공고에서 문서를 먼저 찾는다.

    없으면 이전 공고를 순서대로 추적해
    사용할 수 있는 문서를 찾는다.
    """

    history = build_notice_history(
        notice
    )

    for index, history_notice in enumerate(
        history
    ):

        document = find_document(
            history_notice,
            document_type,
        )

        if document is None:
            continue

        relation = (
            "current"
            if index == 0
            else f"previous_{index}"
        )

        return {
            "found": True,

            "document_type":
                document_type,

            "source_relation":
                relation,

            "version_index":
                index,

            "source_bid_no":
                history_notice.bid_no,

            "source_bid_order":
                history_notice.bid_order,

            "source_title":
                history_notice.title,

            "name":
                document["name"],

            "url":
                document["url"],
        }

    return {
        "found": False,

        "document_type":
            document_type,

        "source_relation":
            None,

        "version_index":
            None,

        "source_bid_no":
            None,

        "source_bid_order":
            None,

        "source_title":
            None,

        "name":
            None,

        "url":
            None,
    }


def list_document_versions(
    notice: Notice,
    document_type: str,
) -> list[dict]:
    """
    현재 공고와 이전 공고들에서
    발견되는 문서 목록을 기록한다.

    실제 문서의 'v1/v2'를 추정하지 않고
    공고 관계를 기준으로 버전 이력을 기록한다.
    """

    history = build_notice_history(
        notice
    )

    versions = []

    for index, history_notice in enumerate(
        history
    ):

        document = find_document(
            history_notice,
            document_type,
        )

        if document is None:
            continue

        versions.append({
            "version_index":
                index,

            "relation":
                (
                    "current"
                    if index == 0
                    else f"previous_{index}"
                ),

            "bid_no":
                history_notice.bid_no,

            "bid_order":
                history_notice.bid_order,

            "notice_kind":
                history_notice.notice_kind,

            "title":
                history_notice.title,

            "filename":
                document["name"],

            "url":
                document["url"],
        })

    return versions