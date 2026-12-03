"""적합도 배점 갱신(score_update) 테스트. 나라장터 API·LLM 없이 가짜 fetch와 임시 폴더로 돈다."""

import json

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from score_update import fields as FD
from score_update import fit as F
from score_update import labels as LB
from score_update import versions as VS
from score_update.backtest import auc
from score_update.graph import build_graph, decide_outcome, initial_state
from score_update.judge import judgments

W0 = {"사법·수사 분야": 20.0, "사업금액 20억 이상": 20.0, "SW가 아닌 용역": 20.0, "AI·지능형 분야": 0.0, "ISP·ISMP 계획수립": 20.0}  # 운영 A 80(12-03)
V0 = {"version": "v0", "status": "approved", "created_at": "2026-11-30", "known_at": 20260819, "weights": W0,
      "thresholds": {"high": 75.0, "medium": 50.0}}


def case(i, label, name, amount, item="정보시스템개발서비스", period="2025H1", opened=20250601):
    return {"period": period, "bid_no": f"R25BK{i:08d}", "bid_ord": "000", "name": name, "org": f"기관{i}",
            "opened_at": opened, "label": label, "telecom": False, "big_bidders": "", "project": f"p{i}",
            "fields": {"status": "확인", "amount": amount, "vat": None, "item_name": item, "item_category": "ICT서비스",
                       "posted_at": 20250501}}


def synthetic(n_pos=12, n_neg=8):
    """사법·수사 공고는 모두 양성, 금액은 양·음 모두 섞음 → 사법 기준의 응찰률 차이가 가장 큼"""
    cases = [case(i, 1, "법원 형사사법 시스템 구축" if i % 2 else "행정 시스템 구축", 30 * 10 ** 8 if i % 3 else 5 * 10 ** 8)
             for i in range(n_pos)]
    cases += [case(100 + i, 0, "행정 시스템 구축", 30 * 10 ** 8 if i % 2 else 5 * 10 ** 8) for i in range(n_neg)]
    return cases


def judg_of(cases):
    return {c["bid_no"] + "-" + c["bid_ord"]: judgments(c) for c in cases}


# ---------------------------------------------------------------- 배점 계산

def test_judgments_use_operation_rules():
    j = judgments(case(1, 1, "법원 AI 시스템 ISMP 수립", 5 * 10 ** 8, item="정보화전략계획서비스"))
    assert j["사법·수사 분야"] is True and j["AI·지능형 분야"] is True
    assert j["사업금액 20억 이상"] is False and j["ISP·ISMP 계획수립"] is False and j["SW가 아닌 용역"] is False
    no_amount = case(2, 1, "행정 시스템", None)
    assert judgments(no_amount)["사업금액 20억 이상"] is None  # 판정 못 함


def test_fit_gives_more_points_to_bigger_bid_rate_lift_and_keeps_a_total():
    cases = synthetic()
    stats = F.criterion_stats(cases, judg_of(cases), 20250630, F.DEFAULT_PARAMS)
    assert stats["사법·수사 분야"]["lift"] > stats["사업금액 20억 이상"]["lift"]
    # Laplace: 충족 6건 모두 양성이어도 응찰률 1이 아님
    assert stats["사법·수사 분야"]["rate_met"] < 1.0
    target, notes = F.target_weights(stats, W0, F.DEFAULT_PARAMS)
    assert F.A_TOTAL == 80.0 and round(sum(target.values()), 6) == F.A_TOTAL
    assert "사례 부족" in notes["SW가 아닌 용역"]  # SW 아님 사례 0건 → 이전 값 유지
    assert target["SW가 아닌 용역"] == W0["SW가 아닌 용역"]


def test_decay_half_life():
    assert F.decay(20250101, 20260101, 12) == pytest.approx(0.5, abs=0.01)
    assert F.decay(20250101, 20250101, 12) == 1.0


def test_cap_changes_limits_each_criterion_to_5_points_and_keeps_total():
    target = {"사법·수사 분야": 40.0, "사업금액 20억 이상": 0.0, "SW가 아닌 용역": 20.0, "AI·지능형 분야": 0.0, "ISP·ISMP 계획수립": 15.0}
    capped = F.cap_changes(target, W0, 5.0)
    assert all(abs(capped[c] - W0[c]) <= 5.0 + 1e-9 for c in W0)
    assert capped["사법·수사 분야"] == 25.0  # 40 → 상한 20+5
    # 자른 뒤 남은 5점은 아직 한계에 닿지 않은 기준에 나눠 합계 80 유지 (사업금액은 하한 15에서 다시 올라감)
    assert sum(capped.values()) == pytest.approx(80.0) and capped["사업금액 20억 이상"] > 15.0


def test_auc():
    assert auc([3, 4], [1, 2]) == 1.0 and auc([1], [1]) == 0.5 and auc([], [1]) is None


# ---------------------------------------------------------------- decide 세 갈래

def test_decide_three_branches():
    assert decide_outcome(W0, W0, 0.70, 0.60)[0] == "rejected"                     # 나빠짐
    big = dict(W0, **{"사법·수사 분야": 25.0, "사업금액 20억 이상": 15.0, "ISP·ISMP 계획수립": 15.0, "AI·지능형 분야": 5.0})
    assert decide_outcome(W0, big, 0.70, 0.71)[0] == "pending"                     # 변화 합계 20 > 10
    small = dict(W0, **{"사법·수사 분야": 22.5, "사업금액 20억 이상": 17.5})
    assert decide_outcome(W0, small, 0.70, 0.70)[0] == "approved"                  # 변화 5, 같음
    assert decide_outcome(W0, small, 0.70, 0.69)[0] == "approved"                  # 허용 범위(0.02) 안


# ---------------------------------------------------------------- select_version

def write_versions(tmp_path, *vs):
    for v in vs:
        VS.save(v, tmp_path)


def test_select_version_date_boundaries(tmp_path):
    v1 = {**V0, "version": "v1", "known_at": 20250617, "created_at": "2026-11-30"}
    v2 = {**V0, "version": "v2", "known_at": 20260301, "created_at": "2026-12-01", "status": "pending_approval"}
    write_versions(tmp_path, V0, v1, v2)
    assert VS.select_version("EVALUATION", 20250618, tmp_path)["version"] == "v1"            # known_at < 게시일
    eq = VS.select_version("EVALUATION", 20250617, tmp_path)                                   # 같은 날은 못 씀
    assert eq["version"] == "v0" and "버전 미확인" in eq["selection"]
    early = VS.select_version("EVALUATION", "2025-01-02", tmp_path)
    assert early["version"] == "v0" and "버전 미확인" in early["selection"]
    late = VS.select_version("EVALUATION", 20261201, tmp_path)                                # v0·v1 둘 다 가능 → 나중에 만든 v1
    assert late["version"] == "v1" and "승인 버전 v1" in late["selection"]
    assert VS.select_version("OPERATION", 20250101, tmp_path)["version"] == "v1"              # known_at이 더 늦은 v0이 아니라 v1, 대기 v2 제외


def test_select_version_uses_latest_approved_by_version_number(tmp_path):
    v9 = {**V0, "version": "v9", "known_at": 20260701}
    v10 = {**V0, "version": "v10", "known_at": 20260612}
    write_versions(tmp_path, V0, v9, v10)
    assert VS.select_version("OPERATION", 20261201, tmp_path)["version"] == "v10"             # 만든 날이 같아도 번호 순서, v10 > v9
    assert VS.select_version("EVALUATION", 20260613, tmp_path)["version"] == "v10"
    early = VS.select_version("EVALUATION", 20260612, tmp_path)                               # known_at이 게시일과 같으면 못 씀
    assert early["version"] == "v0" and "버전 미확인" in early["selection"]
    write_versions(tmp_path, {**v10, "status": "rejected"})
    assert VS.select_version("OPERATION", 20261201, tmp_path)["version"] == "v9"              # 거절된 최신 버전은 건너뜀


def test_saved_versions_keep_v0_in_use():
    """v1(자동 거절)·v2(사람 검토 거절)는 쓰지 않고 v0을 계속 쓴다."""
    assert VS.select_version("OPERATION", 20261201)["version"] == "v0"
    v2 = next(v for v in VS.load_all() if v["version"] == "v2")
    assert v2["status"] == "rejected" and v2["decided_by"] == "조은서(검토)" and v2["approved_by"] is None


# ---------------------------------------------------------------- 그래프

def setup_graph_files(tmp_path, cases):
    labels = [{**c, "fields": None} for c in cases]
    LB.save(labels, tmp_path / "labels.json")
    VS.save(V0, tmp_path / "versions")
    items = {c["bid_no"]: [{"bidNtceNo": c["bid_no"], "bidNtceOrd": "000", "presmptPrce": c["fields"]["amount"],
                            "pubPrcrmntClsfcNm": c["fields"]["item_name"], "pubPrcrmntLrgClsfcNm": "ICT서비스",
                            "bidNtceDt": "2025-05-01 10:00:00"}] for c in cases}
    calls = []

    def fetch(bid):
        calls.append(bid)
        return items[bid]
    st = initial_state(labels_path=str(tmp_path / "labels.json"), cache_dir=str(tmp_path / "cache"),
                       versions_dir=str(tmp_path / "versions"), created_at="2026-11-30")
    return st, fetch, calls


def test_insufficient_samples_ends_without_version(tmp_path):
    st, fetch, calls = setup_graph_files(tmp_path, synthetic(n_pos=4, n_neg=2))
    out = build_graph(fetch=fetch).invoke(st)
    assert out["decision"] == "insufficient" and "사례 부족" in out["reason"]
    assert not (tmp_path / "versions" / "v1.json").exists()
    assert len(calls) == 6 and len(list((tmp_path / "cache").glob("*.json"))) == 6  # 응답 캐시
    calls.clear()
    build_graph(fetch=fetch).invoke(st)
    assert calls == []  # 두 번째는 캐시만 씀


def test_fetch_failure_is_marked_unknown(tmp_path):
    cases = synthetic()
    st, _, _ = setup_graph_files(tmp_path, cases)

    def broken(bid):
        raise ConnectionError("down")
    unknown = FD.fill(json.loads((tmp_path / "labels.json").read_text(encoding="utf-8")), tmp_path / "c2", broken)
    assert len(unknown) == len(cases)


def test_pending_approval_interrupts_and_resumes(tmp_path):
    st, fetch, _ = setup_graph_files(tmp_path, synthetic())
    st["params"] = {"big_change": 0.0, "worse_tolerance": 1.0}  # 어떤 변화든 승인 대기로
    g = build_graph(fetch=fetch, checkpointer=MemorySaver())
    cfg = {"configurable": {"thread_id": "t1"}}
    g.invoke(st, cfg)
    snap = g.get_state(cfg)
    assert snap.next == ("wait_approval",)
    pending = json.loads((tmp_path / "versions" / "v1.json").read_text(encoding="utf-8"))
    assert pending["status"] == "pending_approval"
    assert VS.select_version("OPERATION", 20270101, tmp_path / "versions")["version"] == "v0"  # 대기 버전은 안 씀
    out = g.invoke(Command(resume={"approved": True, "by": "검토자", "at": "2026-12-01"}), cfg)
    saved = json.loads((tmp_path / "versions" / "v1.json").read_text(encoding="utf-8"))
    assert out["version"]["status"] == "approved" and saved["status"] == "approved" and saved["approved_by"] == "검토자"
    assert saved["known_at"] == 20250601 and sum(saved["weights"].values()) == pytest.approx(80.0)


def test_human_rejection_is_recorded_without_approver(tmp_path):
    st, fetch, _ = setup_graph_files(tmp_path, synthetic())
    st["params"] = {"big_change": 0.0, "worse_tolerance": 1.0}
    g = build_graph(fetch=fetch, checkpointer=MemorySaver())
    cfg = {"configurable": {"thread_id": "t2"}}
    g.invoke(st, cfg)
    g.invoke(Command(resume={"approved": False, "by": "검토자", "at": "2026-12-01", "reason": "높음 등급이 빔"}), cfg)
    v = json.loads((tmp_path / "versions" / "v1.json").read_text(encoding="utf-8"))
    assert v["status"] == "rejected" and v["decided_by"] == "검토자" and v["decided_at"] == "2026-12-01"
    assert v["approved_by"] is None and v["approved_at"] is None and "높음 등급이 빔" in v["decision_reason"]
    assert VS.select_version("OPERATION", 20270101, tmp_path / "versions")["version"] == "v0"


def test_rejected_when_backtest_gets_worse(tmp_path):
    st, fetch, _ = setup_graph_files(tmp_path, synthetic())
    st["params"] = {"worse_tolerance": -1.0}  # 같아도 '나빠짐'으로 보게 해서 rejected 갈래 확인
    out = build_graph(fetch=fetch).invoke(st)
    assert out["decision"] == "rejected"
    assert json.loads((tmp_path / "versions" / "v1.json").read_text(encoding="utf-8"))["status"] == "rejected"


def test_thresholds_keep_v0_ratio_of_a_total():
    scaled, points = F.scale_thresholds(V0, dict(W0, **{"AI·지능형 분야": 10.0}))  # A 만점 90
    assert points == {"high": 67.5, "medium": 45.0} and scaled == {"high": 75.0, "medium": 50.0}
    scaled, points = F.scale_thresholds(V0, W0)  # 만점 80 그대로 → 경계도 그대로
    assert points == {"high": 60.0, "medium": 40.0} and scaled == V0["thresholds"]


def test_version_records_threshold_rule_and_decision_params(tmp_path):
    st, fetch, _ = setup_graph_files(tmp_path, synthetic())
    build_graph(fetch=fetch).invoke(st)
    v = json.loads((tmp_path / "versions" / "v1.json").read_text(encoding="utf-8"))
    assert v["thresholds_rule"] == F.THRESHOLDS_RULE and v["thresholds_points"]["high"] == 60.0  # 75% × A 만점 80
    assert v["decision_params"]["big_change"] == 10.0 and v["decision_params"]["worse_tolerance"] == 0.02
    assert "바꿀 수 있음" in v["decision_params"]["note"]
