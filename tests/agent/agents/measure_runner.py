"""runner 교체 회귀 비교: fixture 5건을 runner별로 N회 돌려 결과를 저장하고 핵심 필드를 비교한다.

실행(OPENAI_API_KEY 필요):
    python -m tests.agent.agents.measure_runner run chain 3
    python -m tests.agent.agents.measure_runner compare
"""

import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path

from agent.service import GraphBidReviewAgent
from agent.sources.bid_results import FixtureBidResultSource
from tests.fixtures import BID_RESULTS, FixtureDocumentSource, list_fixtures, load_fixture_request

OUT = Path(__file__).resolve().parents[3] / "log/runner_regression"  # gitignore. 결과 요약은 docs/measurement/runner_regression/


def make_runner(name: str):
    if name == "crew":  # 11-29 회귀 비교 때 잼(log/runner_regression/crew). CrewAI는 12-03에 삭제
        raise SystemExit("crew runner는 CrewAI 삭제로 다시 돌릴 수 없다. 저장된 결과로 compare만 가능")
    if name == "chain":
        from agent.agents.chain_runner import ChainAgentRunner

        return ChainAgentRunner()
    raise SystemExit(f"모르는 runner: {name}")


def key_fields(r: dict) -> dict:
    """회귀 비교 대상: 실행 결과·조건별 판정·근거 출처·적합도 기준·점수."""
    el, fit, fs = r.get("eligibility") or {}, r.get("fitness") or {}, r.get("fit_summary") or {}
    return {
        "status": r["status"],
        "stage": r["stage"],
        "ai_opinion": r.get("ai_opinion"),
        "overall": el.get("overall"),
        "conditions": [
            [c["item"], c["verdict"], c.get("match"), c.get("signal_code"),
             (c.get("evidence") or {}).get("source"), (c.get("evidence") or {}).get("page")]
            for c in el.get("conditions", [])
        ],
        "fitness_opinion": fit.get("opinion"),
        "criteria": [[c["criterion_id"], c["result"]] for c in fit.get("criteria", [])],
        "score": fs.get("score"),
        "error": (r.get("error") or {}).get("code"),
    }


async def run(name: str, rounds: int) -> None:
    for i in range(1, rounds + 1):
        for fid in list_fixtures():
            agent = GraphBidReviewAgent(runner=make_runner(name), doc_source=FixtureDocumentSource(),
                                       bid_source=FixtureBidResultSource(BID_RESULTS))
            res = await agent.analyze(load_fixture_request(fid))
            path = OUT / name / f"{fid}_{i}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(res.model_dump_json(indent=2), encoding="utf-8")
            print(f"[{name} {i}] {fid}: {res.status.value} / {res.ai_opinion}")


def compare() -> None:
    """fixture별로 runner·회차마다 핵심 필드가 몇 가지로 갈리는지 출력한다."""
    seen: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for path in sorted(OUT.glob("*/*.json")):
        fid, _, i = path.stem.rpartition("_")
        k = json.dumps(key_fields(json.loads(path.read_text(encoding="utf-8"))), ensure_ascii=False)
        seen[fid][k].append(f"{path.parent.name}{i}")
    for fid, variants in seen.items():
        print(f"\n## {fid}: {'같음' if len(variants) == 1 else f'{len(variants)}가지로 갈림'}")
        for k, runs in variants.items():
            print(f"- {', '.join(runs)}\n  {k}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "run":
        asyncio.run(run(sys.argv[2], int(sys.argv[3])))
    elif cmd == "compare":
        compare()
    else:
        raise SystemExit(__doc__)
