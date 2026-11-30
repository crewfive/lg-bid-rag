"""적합도 배점 갱신 흐름 (LangGraph).

load_labels → fill_fields → check_samples ─(사례 부족)→ END
                                        └→ fit_weights → cap_changes → backtest → decide
decide ─ 나빠짐 → save_version(rejected) → END
       ├ 변화 큼 → save_pending(pending_approval) → wait_approval(interrupt, 사람 승인·거절) → save_version → END
       └ 나머지 → save_version(approved) → END
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import backtest as BT
from . import fields as FD
from . import labels as LB
from . import versions as VS
from .fit import DEFAULT_PARAMS, THRESHOLDS_RULE, cap_changes, criterion_stats, enough_samples, fit, scale_thresholds, target_weights
from .judge import judgments

BIG_CHANGE = 10.0      # 배점 변화 합계가 이보다 크면 승인 대기
WORSE_TOLERANCE = 0.02  # 본 결과 AUC가 이전 버전보다 이만큼 넘게 낮으면 나빠짐


class UpdateState(TypedDict):
    labels_path: str
    cache_dir: str
    versions_dir: str
    train_periods: list[str]
    eval_period: str
    new_version: str
    parent_version: str
    params: NotRequired[dict]
    created_at: NotRequired[str]
    cases: NotRequired[list[dict]]
    judg: NotRequired[dict[str, dict]]
    unknown_fields: NotRequired[list[str]]
    prev: NotRequired[dict]
    v0: NotRequired[dict]
    as_of: NotRequired[int]
    samples_note: NotRequired[str]
    stats: NotRequired[dict]
    target: NotRequired[dict]
    fit_notes: NotRequired[dict]
    weights: NotRequired[dict]
    backtest: NotRequired[dict]
    decision: NotRequired[Literal["approved", "pending", "rejected", "insufficient"]]
    reason: NotRequired[str]
    version: NotRequired[dict]
    saved: NotRequired[str]
    approval: NotRequired[dict]


def _key(c: dict) -> str:
    return c["bid_no"] + "-" + c["bid_ord"]


def decide_outcome(prev_weights: dict, new_weights: dict, auc_prev: float | None, auc_new: float | None,
                   big_change: float | None = None, tolerance: float | None = None) -> tuple[str, str]:
    """(decision, reason). 나빠짐 → rejected, 변화 큼 → pending, 나머지 → approved."""
    big_change = BIG_CHANGE if big_change is None else big_change
    tolerance = WORSE_TOLERANCE if tolerance is None else tolerance
    change = round(sum(abs(new_weights[c] - prev_weights[c]) for c in new_weights), 2)
    if auc_prev is not None and auc_new is not None and auc_new < auc_prev - tolerance:
        return "rejected", f"본 결과 AUC가 나빠짐({auc_prev} → {auc_new}, 허용 {tolerance})"
    if change > big_change:
        return "pending", f"배점 변화 합계 {change}점 > {big_change} → 사람 승인 필요 (AUC {auc_prev} → {auc_new})"
    return "approved", f"배점 변화 합계 {change}점, AUC {auc_prev} → {auc_new}"


def build_graph(fetch=None, checkpointer=None):
    """fetch: 공고번호 → API items (캐시에 없을 때만 부름). None이면 캐시만 쓴다."""

    def load_labels(s: UpdateState) -> dict:
        cases = LB.load(s["labels_path"])
        allv = VS.load_all(s["versions_dir"])
        prev = next(v for v in allv if v["version"] == s["parent_version"])
        v0 = next(v for v in allv if v["version"] == "v0")  # 등급 경계 비율의 기준
        return {"cases": cases, "prev": prev, "v0": v0, "params": {**DEFAULT_PARAMS, **(s.get("params") or {})}}

    def fill_fields(s: UpdateState) -> dict:
        cases = s["cases"]
        unknown = FD.fill(cases, s["cache_dir"], fetch)
        LB.save(cases, s["labels_path"])
        return {"cases": cases, "unknown_fields": unknown, "judg": {_key(c): judgments(c) for c in cases}}

    def check_samples(s: UpdateState) -> dict:
        train = [c for c in s["cases"] if c["period"] in s["train_periods"]]
        ok, note = enough_samples(train, s["params"])
        out = {"samples_note": note, "as_of": max((c["opened_at"] for c in train), default=0)}
        if not ok:
            out.update(decision="insufficient", reason=f"사례 부족: {note}")
        return out

    def fit_weights(s: UpdateState) -> dict:
        train = [c for c in s["cases"] if c["period"] in s["train_periods"]]
        stats = criterion_stats(train, s["judg"], s["as_of"], s["params"])
        target, notes = target_weights(stats, s["prev"]["weights"], s["params"])
        return {"stats": stats, "target": {c: round(v, 2) for c, v in target.items()}, "fit_notes": notes}

    def cap(s: UpdateState) -> dict:
        return {"weights": cap_changes(s["target"], s["prev"]["weights"], s["params"]["max_step"])}

    def run_backtest(s: UpdateState) -> dict:
        prev = s["prev"]
        out = {}
        for tag, keep in (("포함", lambda c: True), ("통신회선 제외", lambda c: not c["telecom"])):
            train = [c for c in s["cases"] if c["period"] in s["train_periods"] and keep(c)]
            test = [c for c in s["cases"] if c["period"] == s["eval_period"] and keep(c)]
            w = s["weights"] if tag == "포함" else fit(train, s["judg"], prev, s["as_of"], s["params"])["weights"]
            thr = scale_thresholds(s["v0"], w)[0]  # 새 버전 경계 = v0 비율 × 새 A 만점
            new = {"weights": w, "thresholds": thr}
            in_sample = s["eval_period"] in s["train_periods"]
            out[tag] = {
                "본(학습 기간, 이전=고정 / 새=leave-one-out)": {
                    "prev": BT.evaluate(BT.score_with(train, s["judg"], prev), prev["thresholds"]),
                    "new": BT.evaluate(BT.leave_one_out(train, s["judg"], prev, s["as_of"], s["params"]), thr),
                },
                f"참고({s['eval_period']}{', 학습에 포함됨' if in_sample else ''})": {
                    "prev": BT.evaluate(BT.score_with(test, s["judg"], prev), prev["thresholds"]),
                    "new": BT.evaluate(BT.score_with(test, s["judg"], new), thr),
                },
            }
        return {"backtest": out}

    def decide(s: UpdateState) -> dict:
        main = next(iter(s["backtest"]["포함"].values()))
        decision, reason = decide_outcome(s["prev"]["weights"], s["weights"], main["prev"]["auc"], main["new"]["auc"],
                                          (s.get("params") or {}).get("big_change"), (s.get("params") or {}).get("worse_tolerance"))
        return {"decision": decision, "reason": reason}

    def _version(s: UpdateState, status: str) -> dict:
        train = [c for c in s["cases"] if c["period"] in s["train_periods"]]
        return {
            "version": s["new_version"], "parent": s["prev"]["version"], "status": status,
            "created_at": s.get("created_at") or date.today().isoformat(), "known_at": s["as_of"],
            "data_window": {"periods": s["train_periods"], "opened_from": min(c["opened_at"] for c in train),
                            "opened_to": max(c["opened_at"] for c in train)},
            "cases": {"positive": sum(c["label"] for c in train), "negative": sum(1 - c["label"] for c in train),
                      "projects": len({c["project"] for c in train}), "telecom_negatives": sum(c["telecom"] for c in train),
                      "fields_unknown": len([b for b in s.get("unknown_fields", []) if b in {c["bid_no"] for c in train}])},
            "weights": s["weights"], "target_before_cap": s["target"],
            "thresholds": scale_thresholds(s["v0"], s["weights"])[0],
            "thresholds_points": scale_thresholds(s["v0"], s["weights"])[1],
            "thresholds_rule": THRESHOLDS_RULE,
            "decision_params": {"big_change": (s.get("params") or {}).get("big_change") or BIG_CHANGE,
                                "worse_tolerance": (s.get("params") or {}).get("worse_tolerance", WORSE_TOLERANCE),
                                "note": "정한 값, 바꿀 수 있음 (score_update/graph.py BIG_CHANGE·WORSE_TOLERANCE 또는 params의 big_change·worse_tolerance)"},
            "params": s["params"], "criterion_stats": s["stats"], "fit_notes": s["fit_notes"], "backtest": s["backtest"],
            "decision_reason": s["reason"], "approved_by": None, "approved_at": None,
        }

    def save_pending(s: UpdateState) -> dict:
        v = _version(s, "pending_approval")
        return {"version": v, "saved": str(VS.save(v, s["versions_dir"]))}

    def wait_approval(s: UpdateState) -> dict:
        answer = interrupt({"version": s["new_version"], "reason": s["reason"], "weights": s["weights"]})
        return {"approval": answer}

    def save_version(s: UpdateState) -> dict:
        if s["decision"] == "pending":
            a = s.get("approval") or {}
            status = "approved" if a.get("approved") else "rejected"
            ok = status == "approved"  # 거절이면 승인 칸은 비우고 검토자만 decided_by에 남긴다
            v = {**s["version"], "status": status, "decided_by": a.get("by"), "decided_at": a.get("at"),
                 "approved_by": a.get("by") if ok else None, "approved_at": a.get("at") if ok else None,
                 "decision_reason": s["reason"] + f" / 사람 판단: {'승인' if ok else '거절'}"
                                    + (f" ({a['reason']})" if a.get("reason") else "")}
        else:
            v = _version(s, s["decision"])
        return {"version": v, "saved": str(VS.save(v, s["versions_dir"]))}

    g = StateGraph(UpdateState)
    for name, fn in (("load_labels", load_labels), ("fill_fields", fill_fields), ("check_samples", check_samples),
                     ("fit_weights", fit_weights), ("cap_changes", cap), ("backtest", run_backtest), ("decide", decide),
                     ("save_pending", save_pending), ("wait_approval", wait_approval), ("save_version", save_version)):
        g.add_node(name, fn)
    g.add_edge(START, "load_labels")
    g.add_edge("load_labels", "fill_fields")
    g.add_edge("fill_fields", "check_samples")
    g.add_conditional_edges("check_samples", lambda s: END if s.get("decision") == "insufficient" else "fit_weights",
                            {END: END, "fit_weights": "fit_weights"})
    g.add_edge("fit_weights", "cap_changes")
    g.add_edge("cap_changes", "backtest")
    g.add_edge("backtest", "decide")
    g.add_conditional_edges("decide", lambda s: "save_pending" if s["decision"] == "pending" else "save_version",
                            {"save_pending": "save_pending", "save_version": "save_version"})
    g.add_edge("save_pending", "wait_approval")
    g.add_edge("wait_approval", "save_version")
    g.add_edge("save_version", END)
    return g.compile(checkpointer=checkpointer)


def initial_state(**kw: Any) -> UpdateState:
    base = {"labels_path": str(VS.ROOT / "data" / "score_update" / "labels.json"),
            "cache_dir": str(VS.ROOT / "experiments" / "score_update" / "out" / "api_cache"),
            "versions_dir": str(VS.VERSIONS_DIR), "train_periods": ["2025H1"], "eval_period": "2026H1",
            "new_version": "v1", "parent_version": "v0"}
    return {**base, **kw}
