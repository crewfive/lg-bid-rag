"""점수 B(과거 이력) 산출: 실제 개찰결과(데이터 담당 106건 표 + 응찰기록 CSV)로 매칭을 다시 돌려 B를 뽑는다.

대상
- r2 7건: R2 측정(measure_r2) 준비 캐시를 그대로 쓴다. 매칭만 다시(이번엔 후보에 개찰결과가 보임)
- 59건: 배점 갱신 사례(data/score_update/labels.json, LG 응찰 27·미응찰 32). 응찰 여부 라벨은 채점에만 쓴다
흐름(그래프와 같음): 000차수 요청 → 문서(공유 원문, 없으면 나라장터 다운로드) → RFP 분석 → R2 후보(scope.text, 평가 모드)
→ 매칭 Agent → aggregate_cases → B.

실행(.env 값과 BID_RESULTS_XLSX·BID_RESULTS_CSV를 셸에 export):
    python -m tests.agent.agents.measure_b prep      # 59건 요청·문서·RFP 분석(LLM 59회)·R2 후보
    python -m tests.agent.agents.measure_b run 2     # (7 + 59)건 × 2회 매칭
    python -m tests.agent.agents.measure_b report
"""

from __future__ import annotations

import json
import pickle
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.agent.agents.measure_r2 import OUT as R2_OUT
from tests.agent.agents.measure_r3 import ROOT, build_request, local_file

OUT = ROOT / "log/b_scores"  # gitignore
LABELS = ROOT / "data/score_update/labels.json"


def labels() -> dict[str, int]:
    return {c["bid_no"]: c["label"] for c in json.loads(LABELS.read_text(encoding="utf-8"))}


def prep_path(bid: str) -> Path:
    r2 = R2_OUT / "prep" / f"{bid}.pkl"
    return r2 if r2.exists() else OUT / "prep" / f"{bid}.pkl"


def deps():
    from agent.agents.chain_runner import ChainAgentRunner
    from agent.config import get_settings
    from agent.flow.flow import FlowDeps
    from agent.knowledge.loader import get_knowledge
    from agent.sources.bid_results import FixtureBidResultSource, load_bid_results

    s = get_settings()
    assert s.bid_results_xlsx, "BID_RESULTS_XLSX가 필요합니다"
    rows = load_bid_results(s.bid_results_xlsx, s.bid_results_csv)
    return FlowDeps(runner=ChainAgentRunner(), doc_source=None, bid_source=FixtureBidResultSource(rows=rows),
                    knowledge=get_knowledge(), progress=lambda *_: None)


def prep_one(bid: str, d, download) -> None:
    from agent.flow.flow import analyze_requirements
    from agent.knowledge.leakage import target_filters
    from app.services import document_reader
    from app.services.agent_sources import G2BDocumentSource
    from rag.common import RetrievalError
    from rag.r2 import retrieve_candidates

    path = OUT / "prep" / f"{bid}.pkl"
    if prep_path(bid).exists():
        return
    req = build_request(bid)
    if req is None:
        print(f"[{bid}] 000차수 공고 없음 → 제외", flush=True)
        return

    def share_then_download(url: str, filename: str) -> Path:
        """measure_r3.parse_docs처럼 공유 원문을 먼저 쓰고, 없으면 나라장터에서 받는다."""
        src = local_file(bid, filename)
        if src is None:
            return download(url, filename)
        tmp = Path(tempfile.mkdtemp()) / f"doc{Path(filename).suffix.lower()}"
        shutil.copy(src, tmp)
        return tmp

    document_reader.download_document = share_then_download
    docs = [G2BDocumentSource().fetch(a) for a in req.attachments]
    n = req.notice
    filters = target_filters(mode=req.mode, bid_no=n.bid_no, posted_at=n.posted_at)
    summary, _ = analyze_requirements(d, req, docs, [], None, "")
    scope = (summary.scope.text or "").strip()
    if not scope or scope == "기재 없음":  # 그래프와 같게: 질의가 없으면 R2를 부르지 않는다
        cands, err = [], "NOT_RUN"
    else:
        try:
            cands, err = retrieve_candidates(scope, filters, agency=n.demand_org or n.org), None
        except RetrievalError as e:
            cands, err = [], e.to_state()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps(dict(request=req, docs=docs, filters=filters, summary=summary, r2=cands, r2_error=err)))
    parsed = sum(1 for x in docs if x.pages)
    print(f"[{bid}] 문서 {parsed}/{len(docs)} 파싱, RFP 범위 {len(scope)}자, R2 후보 {len(cands)}건"
          f"{' ' + str(err) if err else ''}", flush=True)


def prep() -> None:
    from app.services import document_reader

    original = document_reader.download_document
    d = deps()
    try:
        # shortcut: 다운로드 함수를 모듈 전역으로 바꾸므로 준비는 순서대로 돈다(59건 × 30~40초)
        for bid in labels():
            try:
                prep_one(bid, d, original)
            except Exception as exc:  # noqa: BLE001 한 건 실패로 멈추지 않는다. 다시 실행하면 빠진 것만 돈다
                print(f"[{bid}] 준비 실패: {exc!r}", flush=True)
    finally:
        document_reader.download_document = original


def targets() -> list[str]:
    r2 = sorted(p.stem for p in (R2_OUT / "prep").glob("*.pkl"))
    return r2 + [b for b in labels() if b not in r2 and prep_path(b).exists()]


def run_one(bid: str, rnd: int, d) -> None:
    from langchain_core.callbacks import get_usage_metadata_callback

    from agent.flow.aggregate import aggregate_cases
    from agent.flow.flow import match_candidates
    from agent.flow.score import _history_section

    out = OUT / "runs" / str(rnd) / f"{bid}.json"
    if out.exists():
        return
    item = pickle.loads(prep_path(bid).read_bytes())
    req = item["request"]
    with get_usage_metadata_callback() as cb:
        m = match_candidates(d, req, item["summary"], item["r2"])
    h, _ = aggregate_cases(m.draft, m.results, org=req.notice.org)
    sec = _history_section(h)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "bid_no": bid, "round": rnd, "label": labels().get(bid), "r2_error": item["r2_error"],
        "results": len(m.results), "candidates": [r.bid_no for r in m.candidates],
        "with_result": sum(r.outcome != "미확인" for r in m.candidates),
        "picked": [x.bid_no for x in m.draft.similar],
        "history": h.model_dump(mode="json"),
        "b": {i.key: (None if i.no_data else i.score) for i in sec.items},
        "input_tokens": sum(u.get("input_tokens", 0) for u in cb.usage_metadata.values()),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{rnd}] {bid}: 후보 {len(m.candidates)}건(결과 있음 {sum(r.outcome != '미확인' for r in m.candidates)}), "
          f"선택 {len(m.draft.similar)}, B {[(k, v) for k, v in json.loads(out.read_text())['b'].items()]}", flush=True)


def run(rounds: int, workers: int = 6) -> None:
    d = deps()
    jobs = [(b, r) for r in range(1, rounds + 1) for b in targets()]
    with ThreadPoolExecutor(workers) as ex:
        for f in [ex.submit(run_one, b, r, d) for b, r in jobs]:
            try:
                f.result()
            except Exception as exc:  # noqa: BLE001
                print(f"실패: {exc!r}", flush=True)


def report() -> None:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((OUT / "runs").glob("*/*.json"))]
    for rnd in sorted({r["round"] for r in rows}):
        for name, rs in (("r2 7건", [r for r in rows if r["round"] == rnd and r["label"] is None]),
                         ("라벨 59건", [r for r in rows if r["round"] == rnd and r["label"] is not None])):
            if not rs:
                continue
            def cov(key):
                return sum(r["b"][key] is not None for r in rs)
            print(f"## {rnd}회차 {name} ({len(rs)}건): 동일 기관 계산 {cov('same_org')}, 유사 사업 계산 {cov('similar_projects')}, "
                  f"R2 후보 없음 {sum(not r['candidates'] for r in rs)}, 공고당 매칭 입력 토큰 "
                  f"{sum(r['input_tokens'] for r in rs) // len(rs):,}")
            for lab in (1, 0):
                sub = [r for r in rs if r["label"] == lab]
                for key in ("same_org", "similar_projects"):
                    vals = [r["b"][key] for r in sub if r["b"][key] is not None]
                    if sub:
                        print(f"   - LG {'응찰' if lab else '미응찰'} {len(sub)}건 {key}: 계산 {len(vals)}건"
                              + (f", 평균 {sum(vals) / len(vals):.1f}" if vals else ""))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "prep":
        prep()
    elif cmd == "run":
        run(int(sys.argv[2]))
    elif cmd == "report":
        report()
