"""백테스트: A 적합도 점수로 응찰 여부를 얼마나 가르는지.

- AUC(Mann-Whitney, 동점 0.5) + 층화 부트스트랩 95% 구간(양성·음성을 따로 복원 추출)
- 등급별 응찰률(높음·보통·낮음: 양성/전체 건수)
- leave-one-out: 사업 하나씩 빼고 배점을 계산해 그 사업을 점수 매김(같은 기간 안 학습·평가)
"""

from __future__ import annotations

import random

from .fit import a_score, fit


def auc(pos: list[float], neg: list[float]) -> float | None:
    if not pos or not neg:
        return None
    s = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg)
    return round(s / (len(pos) * len(neg)), 4)


def bootstrap_ci(pos: list[float], neg: list[float], n: int = 2000, seed: int = 7) -> tuple[float, float] | None:
    if not pos or not neg:
        return None
    rnd = random.Random(seed)
    vals = sorted(auc([rnd.choice(pos) for _ in pos], [rnd.choice(neg) for _ in neg]) for _ in range(n))
    return vals[int(0.025 * n)], vals[int(0.975 * n) - 1]


def grade_of(score: float | None, thresholds: dict) -> str:
    if score is None:
        return "보통"
    return "높음" if score >= thresholds["high"] else "보통" if score >= thresholds["medium"] else "낮음"


def grade_rates(scored: list[tuple[float | None, int]], thresholds: dict) -> dict[str, str]:
    out = {}
    for g in ("높음", "보통", "낮음"):
        xs = [lab for s, lab in scored if grade_of(s, thresholds) == g]
        out[g] = f"{sum(xs)}/{len(xs)}"
    return out


def evaluate(scored: list[tuple[float | None, int]], thresholds: dict) -> dict:
    pos = [s if s is not None else -1 for s, lab in scored if lab == 1]
    neg = [s if s is not None else -1 for s, lab in scored if lab == 0]
    ci = bootstrap_ci(pos, neg)
    return {"n_pos": len(pos), "n_neg": len(neg), "auc": auc(pos, neg), "auc_ci95": list(ci) if ci else None,
            "bid_rate_by_grade": grade_rates(scored, thresholds)}


def score_with(cases: list[dict], judg: dict[str, dict], version: dict) -> list[tuple[float | None, int]]:
    return [(a_score(judg[c["bid_no"] + "-" + c["bid_ord"]], version["weights"]), c["label"]) for c in cases]


def leave_one_out(cases: list[dict], judg: dict[str, dict], prev: dict, as_of: int, params: dict) -> list[tuple[float | None, int]]:
    """사업 단위로 하나씩 빼고 학습해 뺀 사업의 사례를 점수 매긴다."""
    out = []
    for proj in sorted({c["project"] for c in cases}):
        train = [c for c in cases if c["project"] != proj]
        v = fit(train, judg, prev, as_of, params)
        out += score_with([c for c in cases if c["project"] == proj], judg, v)
    return out
