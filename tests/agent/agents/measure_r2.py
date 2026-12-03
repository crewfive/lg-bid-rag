"""R2 매칭 효과 측정(1-d): R2 정답 7쌍. 후보만 바꾸고 RFP 분석 결과는 공고당 한 번 만들어 두 조건이 같이 쓴다.

조건
- legacy : 기존 후보 방식. 더미 개찰결과 44건(tests/fixtures/bid_results.json) + select_candidates
- r2     : R2 후보(활성 106건, retrieve_candidates: 질의 = rfp_summary.scope.text, agency = 수요기관). 개찰결과는 운영 기본값(결과 없음)
지표: 정답 후보가 매칭 Agent에 보였나(포함), Agent가 유사·직전 사업으로 골랐나(선택), 후보 수, 입력 토큰, 붙은 R2 분야 참고 수.

입력: 요청·문서는 measure_r3와 같다(나라장터 API 000차수, 공유 원문). RFP 분석은 원본 방식(rfp_text=None), SW 판단은 None.
filters의 사업 그룹은 R2 평가 질문의 값(target_business_group_id)을 쓴다. 정답은 채점에만 쓴다.

실행(.env 값을 셸에 export):
    python -m tests.agent.agents.measure_r2 prep      # 요청·문서·RFP 분석(LLM 7회)·R2 후보
    python -m tests.agent.agents.measure_r2 run 2     # 2조건 × 7건 × 2회
    python -m tests.agent.agents.measure_r2 report
"""

from __future__ import annotations

import csv
import json
import pickle
import sys
from pathlib import Path

from tests.agent.agents.measure_r3 import DATA, R2_REFERENCE, ROOT, build_request, parse_docs

OUT = ROOT / "log/r2_matching"  # gitignore. 결과 요약은 docs/measurement/r2_matching/
EVAL = DATA / "processed/r2_eval_v2_20261201_110010_995977"  # 106건 활성화에 쓴 평가 실행(질문 7개·정답 7쌍)
CONDITIONS = ("legacy", "r2")


def targets() -> dict[str, dict]:
    """대상 공고번호 → {group, posted_at, gold: 정답 후보 공고번호}."""
    queries = {r["target_bid_no"]: r for r in csv.DictReader(open(EVAL / "queries_snapshot.csv", encoding="utf-8-sig"))}
    out = {}
    for q in json.loads((EVAL / "gold_snapshot.json").read_text(encoding="utf-8")):
        row = queries[q["target_bid_no"]]
        out[q["target_bid_no"]] = {"group": row["target_business_group_id"], "posted_at": row["target_posted_at"],
                                   "gold": [l["candidate_bid_no"] for l in q["links"]]}
    return out


def deps(cond: str):
    from agent.agents.chain_runner import ChainAgentRunner
    from agent.flow.flow import FlowDeps
    from agent.knowledge.loader import get_knowledge
    from agent.sources.bid_results import FixtureBidResultSource
    from tests.fixtures import BID_RESULTS

    src = FixtureBidResultSource(BID_RESULTS) if cond == "legacy" else FixtureBidResultSource()
    return FlowDeps(runner=ChainAgentRunner(), doc_source=None, bid_source=src, knowledge=get_knowledge(),
                    progress=lambda *_: None)


def prep() -> None:
    from agent.flow.flow import analyze_requirements
    from rag.common import RetrievalError
    from rag.r2 import retrieve_candidates

    for bid, t in targets().items():
        path = OUT / "prep" / f"{bid}.pkl"
        if path.exists():
            continue
        req = build_request(bid)
        docs = parse_docs(req)
        filters = {"mode": "EVALUATION", "target_posted_at": int(t["posted_at"]), "target_business_group_id": t["group"]}
        summary, _ = analyze_requirements(deps("r2"), req, docs, [], None, "")
        scope = (summary.scope.text or "").strip()
        if not scope or scope == "기재 없음":  # 그래프와 같게: 질의가 없으면 R2를 부르지 않는다(NOT_RUN → 후보 없음)
            cands, err = [], "NOT_RUN"
        else:
            try:
                cands, err = retrieve_candidates(scope, filters, agency=req.notice.demand_org or req.notice.org), None
            except RetrievalError as e:
                cands, err = [], e.to_state()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pickle.dumps(dict(request=req, docs=docs, filters=filters, summary=summary, r2=cands, r2_error=err)))
        print(f"[{bid}] RFP 범위 {len(scope)}자, R2 후보 {len(cands)}건{' ' + str(err) if err else ''}", flush=True)


def run_one(bid: str, cond: str, rnd: int) -> None:
    from langchain_core.callbacks import get_usage_metadata_callback

    from agent.flow.flow import match_candidates
    from rag.r2 import get_suitability_references

    out = OUT / "runs" / f"{cond}_{rnd}" / f"{bid}.json"
    if out.exists():
        return
    item = pickle.loads((OUT / "prep" / f"{bid}.pkl").read_bytes())
    gold = targets()[bid]["gold"]
    with get_usage_metadata_callback() as cb:
        m = match_candidates(deps(cond), item["request"], item["summary"], None if cond == "legacy" else item["r2"])
    refs = []
    if m.selected_ids:
        refs = get_suitability_references(m.selected_ids, item["filters"], reference_path=str(R2_REFERENCE),
                                          allowed_candidate_ids=m.candidate_ids)
    shown = [r.bid_no for r in m.candidates]
    picked = [x.bid_no for x in m.draft.similar] + ([m.draft.predecessor.bid_no] if m.draft.predecessor else [])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "bid_no": bid, "condition": cond, "round": rnd, "gold": gold, "shown": shown, "picked": picked,
        "gold_shown": any(g in shown for g in gold), "gold_picked": any(g in picked for g in gold),
        "refs_ready": sum((r.get("metadata") or r).get("reference_status") == "ready" for r in refs),
        "input_tokens": sum(u.get("input_tokens", 0) for u in cb.usage_metadata.values()),
        "draft": m.draft.model_dump(mode="json"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{cond} {rnd}] {bid}: 후보 {len(shown)}건, 정답 포함 {any(g in shown for g in gold)}, "
          f"선택 {any(g in picked for g in gold)}", flush=True)


def report() -> None:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((OUT / "runs").glob("*/*.json"))]
    print("| 조건 | 회차 | 정답 후보 포함 | 정답 후보 선택 | 공고당 후보 수 | 붙은 분야 참고 | 공고당 입력 토큰 |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for cond in CONDITIONS:
        for rnd in sorted({r["round"] for r in rows if r["condition"] == cond}):
            rs = [r for r in rows if r["condition"] == cond and r["round"] == rnd]
            print(f"| {cond} | {rnd} | {sum(r['gold_shown'] for r in rs)}/{len(rs)} | {sum(r['gold_picked'] for r in rs)}/{len(rs)} "
                  f"| {sum(len(r['shown']) for r in rs) / len(rs):.1f} | {sum(r['refs_ready'] for r in rs)} "
                  f"| {sum(r['input_tokens'] for r in rs) // len(rs):,} |")


def b_scores() -> None:
    """점수 B(과거 이력)를 실제 개찰결과로 계산한다(LLM 없음). 매칭은 저장된 r2 실행의 선택을 그대로 쓴다.
    shortcut: 그 매칭 Agent는 개찰결과 없이('미확인' 행) 골랐다. 결과를 보여 주고 다시 고르게 하려면 run을 새로 돌린다."""
    from agent.agents.matcher.output import MatchDraft
    from agent.config import get_settings
    from agent.flow.aggregate import aggregate_cases
    from agent.flow.score import _history_section
    from agent.knowledge.leakage import filter_bid_results
    from agent.sources.bid_results import load_bid_results

    s = get_settings()
    rows = load_bid_results(s.bid_results_xlsx, s.bid_results_csv)
    print("| 대상 | 회차 | 쓸 수 있는 개찰결과 | 동일 기관 (공고/LG 응찰) | 유사 공고 (고른 수/결과 있음/LG 응찰) | B 점수 |")
    print("| --- | --- | --- | --- | --- | --- |")
    for bid in targets():
        item = pickle.loads((OUT / "prep" / f"{bid}.pkl").read_bytes())
        n = item["request"].notice
        results = filter_bid_results([r for r in rows if r.posted_at < n.posted_at.date()],
                                     mode=item["request"].mode, bid_no=n.bid_no, posted_at=n.posted_at)
        for run in sorted((OUT / "runs").glob(f"r2_*/{bid}.json")):
            rec = json.loads(run.read_text(encoding="utf-8"))
            draft = MatchDraft.model_validate(rec["draft"])
            h, _ = aggregate_cases(draft, results, org=n.org)
            sec = _history_section(h)
            org, sim = h.same_org, h.similar_projects
            print(f"| {bid} | {rec['round']} | {len(results)} | "
                  f"{f'{org.notice_count}/{org.bid_count}' if org else '0/0'} | "
                  f"{len(draft.similar)}/{sim.notice_count if sim else 0}/{sim.bid_count if sim else 0} | "
                  f"{'데이터 없음' if sec.no_data else f'{sec.score:g}/{sec.max:g}'} "
                  f"({', '.join(f'{i.label} {i.score:g}' if not i.no_data else f'{i.label} 없음' for i in sec.items)}) |")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "prep":
        prep()
    elif cmd == "run":
        for rnd in range(1, int(sys.argv[2]) + 1):
            for cond in CONDITIONS:
                for bid in targets():
                    run_one(bid, cond, rnd)
    elif cmd == "report":
        report()
    elif cmd == "b":
        b_scores()
