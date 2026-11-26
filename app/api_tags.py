"""Swagger 묶음(tag). 엔드포인트 경로 앞부분과 1:1로 맞춘다."""

TAG_MVP = "MVP"
TAG_BATCH = "자동수집"
TAG_DECISION = "분석후결정"
TAG_DEV = "단계별확인"
TAG_TEST = "테스트"
TAG_SYSTEM = "시스템"

# Swagger에 보이는 순서와 설명
OPENAPI_TAGS = [
    {
        "name": TAG_MVP,
        "description": (
            "`/analysis` · 화면에 필요한 API. "
            "공고번호 입력 → 분석 → (공고와 원문이 다르면) 확인 요청 판정 → 리포트"
        ),
    },
    {
        "name": TAG_BATCH,
        "description": "`/batch` · 기간을 정해 공고를 한꺼번에 수집하고 규칙 필터에 거는 배치용",
    },
    {
        "name": TAG_DECISION,
        "description": "`/decision` · 리포트를 본 뒤 담당자 최종 결정 저장, 재분석 요청",
    },
    {
        "name": TAG_DEV,
        "description": (
            "`/dev` · 개발용. 분석 내부에서 쓰는 단계(화면값, 이전 공고, RFP, 업종)를 "
            "하나씩 확인"
        ),
    },
    {
        "name": TAG_TEST,
        "description": "`/test` · 디버그·데이터 확인용",
    },
    {
        "name": TAG_SYSTEM,
        "description": "서버 상태 확인",
    },
]
