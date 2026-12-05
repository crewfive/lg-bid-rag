"""그래프 모양을 바꿔도(이슈 #21) 결과와 LLM 호출이 그대로인지 저장해 둔 기준과 비교한다 (가짜 runner, LLM 호출 없음).

기준 파일: tests/workflow/golden/graph_snapshot.json. 결과가 바뀌는 변경을 일부러 했을 때만
`UPDATE_GOLDEN=1 pytest tests/workflow/test_graph_snapshot.py`로 다시 만든다.
"""

import dataclasses
import hashlib
import json
import os
from datetime import date, datetime
from enum import Enum
from pathlib import Path

import pytest
from pydantic import BaseModel

from agent.flow.flow import FlowDeps
from contracts.schemas import ConditionItem, Eligibility, Stage
from tests.agent.flow.test_rag_inputs import r2_candidate
from tests.fakes import FakeRunner
from tests.helpers import DONE_FID, DONE_SCREEN, load_request, make_agent
from workflow import build_graph
from workflow.graph import build_initial_state

GOLDEN = Path(__file__).parent / "golden" / "graph_snapshot.json"
SKIP_KEYS = {"request", "documents"}  # 입력이라 비교하지 않는다


def canon(x):
    if isinstance(x, BaseModel):
        return canon(x.model_dump(mode="json"))
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return {f.name: canon(getattr(x, f.name)) for f in dataclasses.fields(x)}
    if isinstance(x, dict):
        return {str(k.value if isinstance(k, Enum) else k): canon(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [canon(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted((canon(v) for v in x), key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
    if isinstance(x, Enum):
        return x.value
    if isinstance(x, (date, datetime)):
        return x.isoformat()
    if x is None or isinstance(x, (str, int, float, bool)):
        return x
    raise TypeError(f"기준 파일에 담을 수 없는 값: {type(x)}")


def digest(x) -> str:
    return hashlib.sha256(json.dumps(canon(x), ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


class Recording:
    """runner 호출 순서와 넘긴 값(해시)을 기록한다."""

    def __init__(self, inner: FakeRunner):
        self.inner, self.log = inner, []

    def __getattr__(self, name):
        method = getattr(self.inner, name)
        if not callable(method):
            return method

        def call(**kw):
            self.log.append([name, digest(kw)])
            return method(**kw)
        return call


class UnsureAgent(FakeRunner):
    """대기업·중기간을 확인 필요로 남겨 제한 문장 판단을 부른다 (test_service와 같은 설정)."""

    def judge_eligibility(self, **kw):
        draft = super().judge_eligibility(**kw)
        conds = [c.model_copy(update={"verdict": "NEEDS_CHECK", "signal_codes": [], "evidence": None})
                 if c.item in (ConditionItem.LARGE_COMPANY, ConditionItem.SME_COMPETITION) else c
                 for c in draft.conditions]
        return draft.model_copy(update={"conditions": conds})


R2_FOUND = [r2_candidate("R99X1"), r2_candidate("R99X2", "두 번째 과업 요약")]
CASES = {
    # 이름: (fixture, 화면값, runner 설정, R2 결과, 초기 State 추가)
    "done": (DONE_FID, DONE_SCREEN, {}, "EMPTY", {}),
    "patent_non_sw": ("fx_patent_research", None, {}, "EMPTY", {}),
    "kosaf": ("fx_kosaf_ismp", None, {}, "EMPTY", {}),
    "early_exit": ("fx_edufine_pmo", None, {}, "EMPTY", {}),
    "waiting_human": ("fx_kimst_maint", None, {}, "EMPTY", {}),
    "eligibility_rework_fixed": (DONE_FID, DONE_SCREEN, {"verify_fail_keys": {"LARGE_COMPANY:"}, "verify_fail_times": 1},
                                 "EMPTY", {}),
    "eligibility_rework_failed": (DONE_FID, None, {"verify_fail_keys": {"LARGE_COMPANY:"}, "verify_fail_times": 2},
                                  "EMPTY", {}),
    "rfp_rework": (DONE_FID, DONE_SCREEN, {"verify_fail_keys": {"budget", "scope"}, "verify_fail_times": 1}, "EMPTY", {}),
    "rfp_rework_failed": (DONE_FID, DONE_SCREEN, {"verify_fail_keys": {"scope"}, "verify_fail_times": 2}, "EMPTY", {}),
    "no_documents": (DONE_FID, DONE_SCREEN, {}, "EMPTY", {"documents": []}),
    "restriction_review": ("fx_kosaf_ismp", None, {"cls": UnsureAgent}, "EMPTY", {}),
    "r2_found": (DONE_FID, DONE_SCREEN, {}, "FOUND", {}),
    "r2_failed": (DONE_FID, DONE_SCREEN, {}, "FAILED", {}),
    "summary_fails": (DONE_FID, DONE_SCREEN, {"raise_at": "summarize_fitness"}, "EMPTY", {}),
    "resume_rfp": (DONE_FID, DONE_SCREEN, {}, "EMPTY", {"entry_stage": Stage.RFP_ANALYSIS}),
}


def run_case(name, monkeypatch):
    fid, screen, kw, r2_outcome, extra = CASES[name]
    for stub in ("search_r1_qualification", "search_r3", "search_r1_rfp", "prepare_r1_rfp_index"):
        monkeypatch.setattr(f"workflow.graph.{stub}", lambda *_a, **_k: {})
    monkeypatch.setattr("workflow.graph.search_r2_candidates", lambda *_a, **_k: {
        "r2_candidates": R2_FOUND if r2_outcome == "FOUND" else [],
        "retrieval_status": {"r2_candidates": {"outcome": r2_outcome}}})
    kw = dict(kw)
    runner = Recording(kw.pop("cls", FakeRunner)(fid, **kw))
    agent = make_agent(runner.inner)
    deps = FlowDeps(runner=runner, doc_source=agent.doc_source, bid_source=agent.bid_source,
                    knowledge=agent.knowledge, progress=lambda *_: None)
    req = load_request(fid, screen)
    extra = dict(extra)
    if "entry_stage" in extra:  # 담당자가 '가능'으로 답해 RFP 분석부터 다시 도는 경우
        eligible = Eligibility.model_validate(run_case("done", monkeypatch)["eligibility"])
        state = build_initial_state(req, entry_stage=extra.pop("entry_stage"), eligibility=eligible,
                                    human_notes=["담당자: 공고서 p.4 확인"])
    else:
        state = {"request": req}
    state.update(extra)
    out = build_graph(deps, reference_path="unused-in-mock.json").invoke(state)
    # 값은 키별 해시로 저장한다(기준 파일 크기). 어느 키가 달라졌는지는 비교 실패 메시지에 보인다
    result = {k: digest(v) for k, v in out.items() if k not in SKIP_KEYS}
    result.update(workflow_step=out["workflow_step"], status=out["status"],
                  r2_results=len(out["r2_matching"].results) if "r2_matching" in out else None)
    return {"calls": runner.log, "result": result, "eligibility": canon(out["eligibility"])}


def _load():
    return json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}


@pytest.mark.parametrize("name", list(CASES))
def test_graph_snapshot(name, monkeypatch):
    got = run_case(name, monkeypatch)
    if os.environ.get("UPDATE_GOLDEN"):
        golden = _load()
        golden[name] = got
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(golden, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return
    expected = _load().get(name)
    assert expected is not None, "기준 없음: UPDATE_GOLDEN=1로 먼저 만든다"
    assert got["calls"] == expected["calls"]
    assert got["result"] == expected["result"]
    assert got["eligibility"] == expected["eligibility"]


def test_cases_cover_branches():
    """바꾸는 분기마다 기준 사례가 있는지 (재작업·보류-3·제한 문장·R2 0건·해석 실패)."""
    golden = _load()
    names = lambda case: [c[0] for c in golden[case]["calls"]]  # noqa: E731
    assert names("eligibility_rework_fixed").count("judge_eligibility") == 2
    assert names("rfp_rework").count("analyze_requirements") == 2
    assert "judge_eligibility" not in names("no_documents")
    assert "check_restrictions" in names("restriction_review")
    assert "match_similar" not in names("done") and "match_similar" in names("r2_found")
    assert golden["done"]["result"]["r2_results"], "R2 0건이어도 개찰결과는 조회"
    assert golden["summary_fails"]["result"]["status"] == "DONE"
