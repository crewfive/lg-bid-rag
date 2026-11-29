"""R1 질의 설정 (보고서 3-10, 확정 2026-11-22·2026-11-27). 질의 목록은 이 파일 한 곳에만 둔다.

text: 임베딩 검색 질의문, keywords: BM25 질의(kiwipiepy 토큰). 값은 평가 실험과 같다
(experiments/r1_eval/config.py QUERIES, experiments/r1_rfp/measure1.py RFP_QUERIES).
"""

# 자격 판정 근거 (qualification_evidence): Q1~Q6, 질의마다 하이브리드 상위 5
QUALIFICATION_QUERIES = [
    {"id": "Q1", "name": "참가자격 조항", "text": "입찰참가자격 요건",
     "keywords": "입찰참가자격 참가자격 자격요건", "condition": "참가자격"},
    {"id": "Q2", "name": "대기업", "text": "대기업 참여 제한 또는 참여 예외 인정 (소프트웨어진흥법 제48조, 상호출자제한기업집단)",
     "keywords": "대기업 상호출자 제48조 참여", "condition": "LARGE_COMPANY"},
    {"id": "Q3", "name": "중소기업", "text": "중소기업자간 경쟁, 중소기업·소상공인만 참여 가능",
     "keywords": "중소기업 소상공인 중기간경쟁 중소기업자간 제한경쟁", "condition": "SME_COMPETITION"},
    {"id": "Q4", "name": "업종", "text": "입찰참가에 필요한 업종 등록 (소프트웨어사업자 등)",
     "keywords": "업종 등록 소프트웨어사업자 업종코드", "condition": "INDUSTRY"},
    {"id": "Q5", "name": "공동수급", "text": "공동수급·공동이행·분담이행 허용 여부와 구성원 수",
     "keywords": "공동수급 공동이행 분담이행 구성원", "condition": "JOINT_CONTRACT"},
    {"id": "Q6", "name": "지역 제한", "text": "본점 소재지(주된 영업소) 지역 제한",
     "keywords": "본점 소재지 주된영업소 지역제한", "condition": "REGION"},
]
QUALIFICATION_TOP_K = 5
# 분량 상한: 원본 8쪽 방식의 평균 입력 글자 수(평가 측정값, 보고서 6-0). 넘치면 교차 순위가 가장 낮은 청크부터 뺀다
QUALIFICATION_CHAR_CAP = 19_845

# 제안요청서 분석 입력 (rfp_context): RfpSummary 칸마다 하나. 40,000자를 넘을 때만 검색으로 채운다
RFP_QUERIES = [
    {"id": "scope", "text": "사업 범위와 주요 과업 내용, 구축 대상 시스템", "keywords": "과업범위 과업내용 사업범위 구축"},
    {"id": "staffing", "text": "투입 인력 요건, 상주, 기술 등급", "keywords": "투입인력 상주 PM 기술등급"},
    {"id": "track_record", "text": "유사 사업 수행 실적 요구", "keywords": "수행실적 유사사업 실적"},
    {"id": "evaluation", "text": "제안서 평가 기준과 배점", "keywords": "평가 배점 기술평가 정량 정성"},
    {"id": "cautions", "text": "특수 조건, 보안, 하도급, 지체상금", "keywords": "유의사항 보안 하도급 특수조건"},
]
RFP_CHAR_LIMIT = 40_000  # 원본 MAX_DOC_CHARS와 같음
RANK_DEPTH = 50          # 질의마다 순위 목록 길이 (RFP 채우기는 50위까지)

# Agent 문서 검색 도구 (search_documents): Agent 질의 그대로, 상위 3
DOCUMENT_SEARCH_TOP_K = 3
