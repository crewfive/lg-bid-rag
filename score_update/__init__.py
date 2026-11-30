"""확장: 적합도 배점 갱신과 버전 관리 (2026-11-30).

운영 적합도 코드(agent/flow/score.py)는 그대로 두고, 새 응찰 사례로 A 적합도 배점을 다시 계산해 버전으로 저장한다.
- labels: 응찰 기록 CSV → 라벨(양성 LG 응찰 / 음성 다른 대기업만 응찰)
- fields: 금액·세부품명을 나라장터 입찰공고 API로 채움(응답 캐시)
- judge: 운영 criteria_rules.judge_by_rules로 기준 판정
- fit: 배점 계산(반감기, Laplace, ±5 제한, 최소 사례 수)
- backtest: AUC + bootstrap, 등급별 응찰률
- versions: 버전 JSON 저장·선택(평가 모드 누출 방지)
- graph: 갱신 흐름 LangGraph
운영 등급 계산(A+B+C)에는 아직 연결하지 않았다.
"""
