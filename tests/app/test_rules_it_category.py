"""R4: IT와 무관한 세부품명 분류는 규칙 필터에서 제외 (2026-10-17, 세부품명_목록.csv 2026년 1월 184개 품명)."""

import pytest

from app.schemas import Notice
from app.services.rules import apply_pre_filter


def notice(large, name, title="공고"):
    return Notice(bid_no="R1", title=title, agency="기관", classification_large=large, classification_name=name)


@pytest.mark.parametrize("large,name,title", [
    ("교육 및 전문직종/기술서비스", "의료검진서비스", "2027년 건강검진 및 사후관리 위탁 운영"),
    ("교육 및 전문직종/기술서비스", "수학여행서비스", "2학년 제주도 수학여행 위탁 용역"),
    ("여행*숙박*음식*운송 및 보험서비스", "국내여행서비스", "세계사격선수권대회 항공권 구매대행 용역"),
    ("행사관리 및 기타 사업 지원서비스 ", "기타행사기획및대행서비스", "경기과학문화페스타 행사 대행 용역"),
    ("기술용역", "토목설계용역", "국도77호선 실시설계용역"),
    ("시설물관리 및 청소서비스", "건물청소서비스", "청소 용역"),
])
def test_non_it_categories_are_excluded(large, name, title):
    r = apply_pre_filter(notice(large, name, title))
    assert r.decision == "excluded"
    assert any(h.rule_id == "R4_NOT_IT_CATEGORY" for h in r.hard_exclusions)


@pytest.mark.parametrize("large,name", [
    ("ICT 서비스", "정보시스템개발서비스"),          # 여행 예약 사이트 구축도 품명은 이것
    ("ICT 서비스", "인터넷지원개발서비스"),
    ("행사관리 및 기타 사업 지원서비스 ", "기타사업지원서비스"),  # 해양AI·전자지불 (LG 응찰)
    ("연구조사서비스", "기타연구조사서비스"),          # 국세청 예타 대응 (LG 응찰)
    ("연구조사서비스", "지식재산및특허연구조사서비스"),  # 특허 (LG 응찰)
    ("기술용역", "정보통신감리용역"),                # IT로 판단하기로 한 예외
    ("기술용역", "정보통신설계용역"),
    ("교육 및 전문직종/기술서비스", "정보화교육서비스"),
    (None, None),                                   # 분류를 모르면 통과
])
def test_it_or_unknown_categories_pass(large, name):
    assert not any(h.rule_id == "R4_NOT_IT_CATEGORY" for h in apply_pre_filter(notice(large, name)).hard_exclusions)
