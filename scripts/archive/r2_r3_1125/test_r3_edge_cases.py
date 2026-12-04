from unittest.mock import patch

from rag.common import RetrievalError
from rag.r3 import retrieve


def main():
    query = "대기업 참여 예외 인정 조건"

    # 1. 모든 자료보다 이른 날짜: 정상 검색 0건이어야 합니다.
    empty_filters = {
        "mode": "EVALUATION",
        "target_posted_at": 19000101,
        "target_business_group_id": "BG_TEST",
    }

    with patch(
        "rag.r3.make_embedding_client",
        side_effect=AssertionError("0건 검색에서 API를 호출했습니다."),
    ):
        results = retrieve(query, empty_filters)

    assert results == [], f"빈 리스트 예상, 실제: {results}"
    print("[통과] 후보가 없으면 API 호출 없이 [] 반환")

    # 2. 평가 모드의 필수 사업그룹 누락: 오류여야 합니다.
    invalid_filters = {
        "mode": "EVALUATION",
        "target_posted_at": 20260106,
    }

    with patch(
        "rag.r3.make_embedding_client",
        side_effect=AssertionError("잘못된 필터로 API를 호출했습니다."),
    ):
        try:
            retrieve(query, invalid_filters)
        except RetrievalError as error:
            state = error.to_state()
            print("오류 상태:", state)

            assert state["reason"] == "invalid_filter"
            assert state["retryable"] is False
            print("[통과] 잘못된 필터는 재시도 불가 오류로 구분")
        else:
            raise AssertionError(
                "잘못된 필터인데 RetrievalError가 발생하지 않았습니다."
            )

    print("\n정상 0건·잘못된 필터 구분 테스트 완료")


if __name__ == "__main__":
    main()