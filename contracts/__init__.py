"""API 서버(app)와 에이전트 모듈(agent)이 함께 쓰는 계약.

- schemas.py   : 요청·응답 Pydantic 모델과 enum (AnalyzeRequest, AnalysisResult 등)
- interface.py : BidReviewAgent 추상 클래스

의존 방향: agent → contracts, app → contracts.
agent는 app을 import하지 않는다. app은 구현체를 만들 때(workflow.factory)와
문서 공급자를 끼울 때(agent.sources.documents)만 agent를 쓴다.
계약을 바꿀 때는 양쪽 담당자가 함께 확인한다.
"""
