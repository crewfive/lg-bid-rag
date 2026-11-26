"""적합도 근거 표시를 DB와 분석 API 없이 Streamlit에서 확인한다."""

import json
import sys
from copy import deepcopy
from pathlib import Path

from streamlit.testing.v1 import AppTest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
import api_client  # noqa: E402


def test_fitness_evidence_buttons_and_details(monkeypatch):
    sample = json.loads((ROOT / "tests/samples/analysis_result_done.json").read_text(encoding="utf-8"))
    result = deepcopy(sample)
    result["notice"].update({
        "name": "AI 사법 ISMP 계획수립", "amount": 2_500_000_000,
        "source_url": "https://example.com/notice",
    })
    criteria = result["fitness"]["criteria"]
    bases = {
        "C1": "공고명에 '사법' 포함 → 사법·수사 분야 (코드 판정)",
        "C2": "공고 사업금액 25.0억 ≥ 20억 (코드 판정)",
        "C4": "공고명에 'AI' 포함 → AI·지능형 분야 (코드 판정)",
        "C5": "공고명에 'ISMP' 포함, 공고 사업금액 25.0억 ≥ 10억 (코드 판정)",
    }
    for criterion in criteria:
        if criterion["criterion_id"] in bases:
            criterion["basis"] = bases[criterion["criterion_id"]]
            criterion["evidence"] = None
    for criterion_id in ("C4", "C5"):
        criteria.append({"criterion_id": criterion_id, "criterion": criterion_id,
                         "result": "MET", "basis": bases[criterion_id], "evidence": None})
    criteria.append({"criterion_id": "A", "criterion": "Agent 판정", "result": "MET",
                     "basis": "Agent 문서 판단", "evidence": None})
    criteria.append({"criterion_id": "OLD", "criterion": "과거 문서 근거", "result": "MET",
                     "basis": "문서 근거", "evidence": {"label": "구형 근거", "source": "RFP"}})
    result["rfp_summary"]["budget"]["amount"] = 3_000_000_000

    monkeypatch.setattr(api_client, "get_analysis", lambda *_: {"result": result})
    monkeypatch.setattr(api_client, "health_check", lambda: {"status": "ok"})
    monkeypatch.setattr(api_client, "_post", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("POST called")))

    app = AppTest.from_file(str(ROOT / "ui/app.py"), default_timeout=15)
    app.session_state["page"] = "detail"
    app.session_state["selected_bid"] = "TEST-RULE"
    app.session_state["selected_bid_order"] = "000"
    app.run()
    assert not app.exception, app.exception
    def button(key):
        return next((b for b in app.button if b.key == key), None)

    for index, criterion_id in ((0, "C1"), (1, "C2"), (2, "C4"), (3, "C5")):
        key = f"fit_evidence_TEST-RULE_000_{index}"
        assert button(f"{key}_button").label == "근거 보기", criterion_id
        button(f"{key}_button").click().run()
        assert not app.exception, app.exception
        rendered = "\n".join(element.value for element in [*app.text, *app.markdown])
        assert f"판정 이유: {bases[criterion_id]}" in rendered
        if criterion_id == "C2":
            assert "추정가격: 2,500,000,000원" in rendered
            assert "제안요청서 사업금액: 3,000,000,000원" not in rendered
            assert "공고명: AI 사법 ISMP 계획수립" not in rendered
        else:
            assert "공고명: AI 사법 ISMP 계획수립" in rendered
        if criterion_id == "C5":
            assert "추정가격: 2,500,000,000원" in rendered
        button(f"{key}_button").click().run()

    assert button("fit_evidence_TEST-RULE_000_4_button") is None
    old_button = button("fit_evidence_TEST-RULE_000_5_button")
    assert old_button.label == "근거 보기"
    old_button.click().run()
    rendered = "\n".join(element.value for element in [*app.text, *app.markdown])
    assert "원문 검증 상태: 원문 대조 불가" in rendered
    assert "판정 이유: 문서 근거" not in rendered
