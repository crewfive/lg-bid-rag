"""A 적합도 배점 계산.

- 오래된 사례 가중치: 반감기 half_life_months (기준일 as_of와 개찰일 사이 개월 수)
- 기준별 응찰률: 판정된 사례만(None 제외), (가중 양성 + 1) / (가중 전체 + 2) (Laplace)
- 응찰률 차이(충족 − 미충족)가 0보다 큰 기준에 A 합계(운영 score.py 배점 합, 12-03부터 80)를 차이에 비례해 나눈다. 0 이하면 0점.
- 기준마다 충족·미충족이 각 min_feature_cases(기본 3) 사업 미만이면 그 기준은 이전 버전 값을 유지한다.
- 이전 버전 대비 기준당 ±max_step(기본 5)만 바꾼다(합계 A_TOTAL 유지).
- 등급 경계는 학습하지 않는다: v0 경계가 v0 A 만점에서 차지하는 비율 × 새 A 만점 (scale_thresholds).
"""

from __future__ import annotations

from datetime import datetime

from agent.flow.score import CRITERION_RULES

A_TOTAL = float(sum(r.max for r in CRITERION_RULES.values()))  # 운영 A 만점과 같게(12-03 A:B = 8:2 → 80)
DEFAULT_PARAMS = {"half_life_months": 12, "max_step": 5.0, "min_feature_cases": 3,
                  "min_pos_projects": 10, "min_neg_projects": 5, "laplace": 1.0}


def _date(v: int) -> datetime:
    return datetime.strptime(str(v), "%Y%m%d")


def decay(opened_at: int, as_of: int, half_life_months: float) -> float:
    months = max(0.0, (_date(as_of) - _date(opened_at)).days / 30.4375)
    return 0.5 ** (months / half_life_months)


def enough_samples(cases: list[dict], params: dict) -> tuple[bool, str]:
    pos = {c["project"] for c in cases if c["label"] == 1}
    neg = {c["project"] for c in cases if c["label"] == 0}
    ok = len(pos) >= params["min_pos_projects"] and len(neg) >= params["min_neg_projects"]
    return ok, f"양성 {len(pos)}사업(기준 {params['min_pos_projects']}), 음성 {len(neg)}사업(기준 {params['min_neg_projects']})"


def criterion_stats(cases: list[dict], judg: dict[str, dict], as_of: int, params: dict) -> dict[str, dict]:
    """기준 → {met: (가중 양성, 가중 전체, 사례 수), not_met: (…), lift}"""
    lp = params["laplace"]
    out = {}
    for crit in next(iter(judg.values())).keys() if judg else []:
        acc = {True: [0.0, 0.0, set()], False: [0.0, 0.0, set()]}
        for c in cases:
            v = judg[c["bid_no"] + "-" + c["bid_ord"]][crit]
            if v is None:
                continue
            w = decay(c["opened_at"], as_of, params["half_life_months"])
            acc[v][0] += w * c["label"]
            acc[v][1] += w
            acc[v][2].add(c["project"])
        rate = {k: (a[0] + lp) / (a[1] + 2 * lp) for k, a in acc.items()}
        out[crit] = {"met": (round(acc[True][0], 3), round(acc[True][1], 3), len(acc[True][2])),
                     "not_met": (round(acc[False][0], 3), round(acc[False][1], 3), len(acc[False][2])),
                     "rate_met": round(rate[True], 4), "rate_not_met": round(rate[False], 4),
                     "lift": round(rate[True] - rate[False], 4)}
    return out


def target_weights(stats: dict[str, dict], prev: dict[str, float], params: dict) -> tuple[dict[str, float], dict[str, str]]:
    """이전 값을 유지할 기준과 새로 나눌 기준을 정해 목표 배점을 만든다. (배점, 기준별 메모)"""
    m = params["min_feature_cases"]
    keep = {c: prev[c] for c, s in stats.items() if s["met"][2] < m or s["not_met"][2] < m}
    notes = {c: f"사례 부족(충족 {stats[c]['met'][2]}·미충족 {stats[c]['not_met'][2]}사업) → 이전 값 유지" for c in keep}
    free = [c for c in stats if c not in keep]
    budget = A_TOTAL - sum(keep.values())
    lifts = {c: max(0.0, stats[c]["lift"]) for c in free}
    total_lift = sum(lifts.values())
    out = dict(keep)
    if not free:
        return out, notes
    if total_lift <= 0:  # 새로 판단할 근거가 없으면 이전 값 유지
        for c in free:
            out[c] = prev[c]
            notes[c] = "응찰률 차이 없음 → 이전 값 유지"
        return out, notes
    for c in free:
        out[c] = budget * lifts[c] / total_lift
        notes[c] = f"응찰률 차이 {stats[c]['lift']:+.3f}"
    return out, notes


def cap_changes(target: dict[str, float], prev: dict[str, float], max_step: float, total: float = A_TOTAL) -> dict[str, float]:
    """기준당 이전 값 ±max_step 안으로 자르고, 합계가 total이 되도록 남은 몫을 아직 한계에 닿지 않은 기준에 나눈다."""
    lo = {c: max(0.0, prev[c] - max_step) for c in target}
    hi = {c: prev[c] + max_step for c in target}
    w = {c: min(max(target[c], lo[c]), hi[c]) for c in target}
    for _ in range(50):
        gap = total - sum(w.values())
        if abs(gap) < 1e-9:
            break
        movable = [c for c in w if (gap > 0 and w[c] < hi[c] - 1e-12) or (gap < 0 and w[c] > lo[c] + 1e-12)]
        if not movable:
            break
        share = gap / len(movable)
        for c in movable:
            w[c] = min(max(w[c] + share, lo[c]), hi[c])
    return {c: round(v, 2) for c, v in w.items()}


THRESHOLDS_RULE = ("v0 경계가 v0 A 만점에서 차지하는 비율 × 새 버전 A 만점 (학습하지 않고 비율만 유지). "
                   "점수는 A 만점 기준 100점 환산이라 A 만점이 같으면 경계도 같다. thresholds_points는 원점수 경계")


def scale_thresholds(v0: dict, weights: dict[str, float]) -> tuple[dict, dict]:
    """(100점 환산 경계, 원점수 경계). v0 경계(100점 환산)를 v0 A 만점 원점수로 바꾼 비율을 새 A 만점에 곱한다."""
    new_total = sum(weights.values())
    # v0 경계 원점수 = t/100 × v0 만점 → 비율 = t/100 → 새 원점수 경계 = t/100 × 새 만점
    points = {k: round(t / 100 * new_total, 2) for k, t in v0["thresholds"].items()}
    scaled = {k: round(p / new_total * 100, 2) if new_total else v0["thresholds"][k] for k, p in points.items()}
    return scaled, points


def a_score(j: dict[str, bool | None], weights: dict[str, float]) -> float | None:
    """A 적합도만의 100점 환산. 판정 못 한 기준은 운영처럼 미충족으로 본다."""
    total = sum(weights.values())
    if total <= 0:
        return None
    return round(sum(w for c, w in weights.items() if j.get(c)) / total * 100, 1)


def fit(cases: list[dict], judg: dict[str, dict], prev: dict, as_of: int, params: dict | None = None) -> dict:
    """새 배점(이전 대비 ±제한 적용 전·후)과 근거."""
    params = {**DEFAULT_PARAMS, **(params or {})}
    stats = criterion_stats(cases, judg, as_of, params)
    target, notes = target_weights(stats, prev["weights"], params)
    capped = cap_changes(target, prev["weights"], params["max_step"])
    return {"stats": stats, "target": {c: round(v, 2) for c, v in target.items()}, "weights": capped,
            "thresholds": dict(prev["thresholds"]), "notes": notes, "params": params}
