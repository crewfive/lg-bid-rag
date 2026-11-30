"""배점 버전 저장·선택.

한 버전 = data/score_versions/{version}.json. known_at(정수 YYYYMMDD)은 그 버전을 만들 때 쓴 사례 중 가장 늦게 알려진 날이다.
select_version: 운영 모드는 가장 최근에 만든 승인 버전, 평가 모드는 known_at < 대상 게시일인 승인 버전 중 가장 최근에 만든 것.
'최근'은 버전 번호 순서다(known_at은 누출 방지에만 쓴다. 다시 계산하면 만든 날이 바뀌므로 created_at으로 고르지 않는다)
(rag/common 누출 방지와 같은 원리). 쓸 버전이 없으면 v0에 "버전 미확인" 표시를 붙여 돌려준다.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSIONS_DIR = ROOT / "data" / "score_versions"


def save(version: dict, versions_dir: str | Path = VERSIONS_DIR) -> Path:
    d = Path(versions_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{version['version']}.json"
    path.write_text(json.dumps(version, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load_all(versions_dir: str | Path = VERSIONS_DIR) -> list[dict]:
    d = Path(versions_dir)
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("v*.json"))] if d.exists() else []


def _to_int(v) -> int:
    if isinstance(v, int):
        return v
    if hasattr(v, "strftime"):
        return int(v.strftime("%Y%m%d"))
    return int(re.sub(r"\D", "", str(v))[:8])


def _number(version: dict) -> int:
    """'v10' → 10 (글자 순서로는 v10이 v9보다 앞이라 숫자로 비교한다)"""
    return int(version["version"].removeprefix("v"))


def select_version(mode: str, target_posted_at, versions_dir: str | Path = VERSIONS_DIR) -> dict:
    """mode: "OPERATION" | "EVALUATION". 반환 버전 dict에 selection 메모를 붙인다."""
    mode = getattr(mode, "value", mode)
    versions = load_all(versions_dir)
    approved = [v for v in versions if v.get("status") == "approved"]
    if mode == "EVALUATION":
        posted = _to_int(target_posted_at)
        approved = [v for v in approved if v["known_at"] < posted]
    if approved:
        best = max(approved, key=_number)
        return {**best, "selection": f"{mode}: 승인 버전 {best['version']} (known_at {best['known_at']})"}
    v0 = next((v for v in versions if v["version"] == "v0"), None)
    if v0 is None:
        raise FileNotFoundError(f"v0 버전 파일이 없습니다: {versions_dir}")
    return {**v0, "selection": f"{mode}: 버전 미확인 (대상 게시일 이전에 승인된 버전 없음) → v0"}


def build_v0(created_at: str | None = None) -> dict:
    """v0 = 지금 운영 score.py 고정값. known_at = 기준표 18사업 결과 줄(leak_fields.csv row_kind=result)의 known_at 중 가장 늦은 날."""
    from agent.flow import score
    from agent.knowledge.loader import get_knowledge

    bids = {b for p in get_knowledge().project_cases for b in p.bid_nos}
    with open(ROOT / "data" / "leak_fields.csv", encoding="utf-8-sig") as f:
        known = [int(r["known_at"]) for r in csv.DictReader(f) if r["row_kind"] == "result" and r["bid_no"] in bids]
    return {
        "version": "v0", "parent": None, "status": "approved",
        "created_at": created_at or date.today().isoformat(), "known_at": max(known),
        "data_window": {"source": "기준표_2026 사업 사례 18사업 중 15건 (agent/flow/score.py 고정값)"},
        "cases": {"positive": 10, "negative": 5, "projects": 15, "note": "원본 15건은 특정할 수 없음(experiments/score_update/report.md)"},
        "weights": {name: rule.max for name, rule in score.CRITERION_RULES.items()},
        "thresholds": {"high": score.GRADE_HIGH_MIN, "medium": score.GRADE_MEDIUM_MIN},
        "params": None, "backtest": None, "approved_by": "원본 고정값", "approved_at": None,
        "notes": f"known_at: leak_fields.csv 결과 줄 {len(known)}개 중 가장 늦은 날",
    }
