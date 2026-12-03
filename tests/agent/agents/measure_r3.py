"""R3 판정 효과 측정: 정답셋 49건 × 3조건 × N회. 자격 판정 단계만 돌린다(정답이 자격 판정뿐).

조건 (문서·모델·프롬프트·가드는 같다)
- crew : CrewAI 기준선. CrewAgentRunner + R1 없음(원본 키워드 방식) + 자격확인 시트 사례 (CrewAI 삭제 전에 잰다)
- nor1 : LangChain runner + R1 없음 + 자격확인 시트 사례
- base : 현재 시스템. 자격확인 시트 사례 + pick_cases (precedents=None)
- pool : R3 선례 72건 풀 전체(누출 필터 후) + pick_cases. 풀 순서는 문서 스냅샷 순서(검색 순위 아님)
- r3   : R3 조건별 검색. R1 자격 근거를 질의 종류(query_ids)별로 묶어 조건마다 질의 → 조건별 상위 5를
         순위대로 번갈아 합치고 중복 제거, 최대 10건 (설계 4-6 build_eligibility_query "현재 조항·조건 → 질의", 4-3 상한 10)
- graph: 최종 시스템. 서버와 같은 GraphBidReviewAgent.analyze()(LangGraph + R1·R3·R2, 적합도까지).
         참고 JSON·개찰결과는 .env(R3_REFERENCE_PATH·R2_REFERENCE_PATH·BID_RESULTS_*). 공고별 전체 결과는 runs/graph_<n>/<공고>.result.json
crew→nor1 = runner 교체, nor1→base = R1, base→r3 = R3 연동 총효과, pool→r3 = 검색으로 고른 효과, crew→graph = 최종 전후 비교.
crew는 LLM 호출이 LangChain 콜백에 안 잡혀 입력 토큰이 0으로 나온다(미측정).

입력
- 요청: 나라장터 API(000차수) → prepare_real_notice → build_analyze_request (서버와 같은 경로), mode=EVALUATION
- 문서: G2BDocumentSource 그대로, 다운로드만 공유 원문(RAGData/documents/공고문서/<공고번호>/000/)으로 바꾼다
- R1: index_notice → qualification_evidence (실패하면 None = 원본 키워드 방식)
- R3 참고 정보: 초안 72건에 데이터 담당 검토본(12-03, 판정·신호·근거·known_at 확정)을 덮어쓴 측정용 사본.

실행(.env 값을 셸에 export, OPENAI_API_KEY·G2B_API_KEY 필요):
    python -m tests.agent.agents.measure_r3 refs                 # 측정용 참고 정보(R3·R2) 사본 생성
    python -m tests.agent.agents.measure_r3 prep                 # 요청·문서·R1·R3 준비 (LLM 없음)
    python -m tests.agent.agents.measure_r3 run 2 base,r3        # 조건 × 2회 (조건 생략 시 CONDITIONS). crew는 12-03 이후 실행 불가
    python -m tests.agent.agents.measure_r3 run 2 graph 3        # 최종 시스템(그래프), 동시 3건
    python -m tests.agent.agents.measure_r3 report               # 채점 표
"""

from __future__ import annotations

import csv
import json
import logging
import os
import pickle
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "log/r3_eligibility"  # gitignore. 결과 요약은 docs/measurement/r3_eligibility/
DATA = Path(os.environ.get("RAG_DATA_ROOT", ""))
DOCS = DATA / "documents/공고문서"
# 측정용 참고 정보(refs 명령이 만든다). 원본: R3 초안(pending), R2 분야 검수본(approved, known_at 없음)
R3_TEMPLATE = DATA / "processed/r3_case_references_v2.json"  # prepare_r3_data.py --reference-template
R2_REVIEWED = DATA / "processed/r2_field_references_v4_106_rebound_20261201.json"
REFERENCE = DATA / "processed/r3_case_references_measure_20261203.json"
R3_REVIEWED = ROOT / "정답파일_공유/R3_판단선례_검토완료_20261203.xlsx"  # 평가 정답이 아니라 선례 참고 정보 검토본(안내 시트)
R2_REFERENCE = DATA / "processed/r2_field_references_measure_20261201.json"
GOLD = ROOT / "정답파일_공유/정답셋30_제안.xlsx"  # 채점에만 쓴다. Agent 입력에 넣지 않는다
CONDITIONS = ("base", "pool", "r3")
# R1 근거 전체를 이은 질의 1개(그래프 r3_query_from_r1)는 47건 중 19건이 임베딩 한도(8,192토큰)를 넘었다(8,903~11,258자).
# 자르면 뒤쪽 조항이 빠져(44건 잘림) 설계와 달라지므로 조건별 질의로 한다. 조건별 질의는 최대 약 4,000자.
R3_CONDITION_QUERIES = ("Q2", "Q3", "Q4", "Q5", "Q6")  # 대기업·중소기업·업종·공동수급·지역 (Q1 참가자격 조항 전체는 조건이 아님)
R3_PER_QUERY, R3_TOTAL = 5, 5  # 그래프 R3 노드 top_k와 같게
log = logging.getLogger("measure_r3")


# ---------------------------------------------------------------- 정답

def gold() -> dict[str, str]:
    from openpyxl import load_workbook

    rows = list(load_workbook(GOLD, read_only=True, data_only=True)["정답셋30"].iter_rows(values_only=True))
    h = rows[0]
    return {r[h.index("공고번호")]: r[h.index("정답 판정")] for r in rows[1:] if r[h.index("공고번호")]}


def expected(label: str) -> str:
    """정답 보류·보류-3 = 시스템 NEEDS_CHECK (계획 7-1)."""
    return {"가능": "ELIGIBLE", "불가": "INELIGIBLE"}.get(label, "NEEDS_CHECK")


# ---------------------------------------------------------------- 요청·문서

def notice_000(bid_no: str):
    """collect_real_notice_by_bid_no와 같은 조회. 가장 높은 차수 대신 000차수를 쓴다(정답이 000차수 기준)."""
    import requests

    from app.services import collector as C

    res = requests.get(f"{C.BASE_URL}/getBidPblancListInfoServc", timeout=20, params={
        "ServiceKey": C.G2B_API_KEY, "pageNo": 1, "numOfRows": 100, "type": "json",
        "inqryDiv": "2", "bidNtceNo": bid_no})
    res.raise_for_status()
    items = res.json().get("response", {}).get("body", {}).get("items", []) or []
    items = [items] if isinstance(items, dict) else items
    notices = [C.convert_to_notice(i) for i in items if str(i.get("bidNtceNo", "")).strip() == bid_no]
    return next((n for n in notices if (n.bid_order or "000") == "000"), None)


def build_request(bid_no: str):
    from app.services.agent_bridge import build_analyze_request
    from app.services.industry import get_bid_license_limits
    from app.services.pipeline import prepare_real_notice
    from contracts.schemas import Mode

    notice = notice_000(bid_no)
    if notice is None:
        return None
    prepared = prepare_real_notice(notice)
    try:
        limits = get_bid_license_limits(bid_no=bid_no, bid_order="000")
    except Exception as e:  # noqa: BLE001 서버도 실패해도 진행
        log.warning("[%s] 면허제한 조회 실패: %s", bid_no, e)
        limits = None
    return build_analyze_request(prepared, request_id=f"measure_{bid_no}", mode=Mode.EVALUATION, license_limits=limits)


def local_file(bid_no: str, file_name: str) -> Path | None:
    folder = DOCS / bid_no / "000"
    if not folder.is_dir():
        return None
    files = sorted(folder.iterdir())
    return next((f for f in files if f.name == file_name), None) or next((f for f in files if f.name.endswith(file_name)), None)


def parse_docs(req):
    """서버의 G2BDocumentSource로 파싱한다. 다운로드만 공유 원문 복사로 바꾼다(없는 파일은 다운로드 실패로 남음)."""
    from app.services import document_reader
    from app.services.agent_sources import G2BDocumentSource

    def from_share(url: str, filename: str) -> Path:
        src = local_file(req.notice.bid_no, filename)
        if src is None:
            raise FileNotFoundError(f"공유 원문 없음: {filename}")
        tmp = Path(tempfile.mkdtemp()) / f"doc{Path(filename).suffix.lower()}"
        shutil.copy(src, tmp)
        return tmp

    original = document_reader.download_document
    document_reader.download_document = from_share
    try:
        return [G2BDocumentSource().fetch(a) for a in req.attachments]
    finally:
        document_reader.download_document = original


# ---------------------------------------------------------------- 검색

def r1_pages(req, docs, filters):
    from rag.common import RetrievalError
    from rag.r1 import index_notice, qualification_evidence

    bid, ord_ = req.notice.bid_no, req.notice.bid_ord
    try:
        index_notice(bid, ord_, docs)
        return qualification_evidence(bid, ord_, filters, docs=docs), None
    except RetrievalError as e:
        return None, e.to_state()


def r3_hits(query: str, filters: dict, top_k: int):
    from rag.common import RetrievalError
    from rag.r3 import retrieve_for_agent

    try:
        return retrieve_for_agent(query, filters, top_k=top_k, pool_size=max(20, top_k), reference_path=str(REFERENCE),
                                  method="hybrid_weighted", vector_weight=1.0, bm25_weight=2.0), None
    # 측정 조건 고정: 팀 채택값 가중 1:2(PR #5)
    except RetrievalError as e:
        return [], e.to_state()


def make_refs() -> None:
    """측정용 참고 정보 사본을 만든다(원본은 그대로).

    - R3: 초안 72건에 검토본(12-03)의 판정·신호·근거·known_at을 덮어쓴다. 판정이 다르면 멈춘다(검토 결과 바뀐 건 0건)
    - R2: 분야 검수 17건(approved)은 그대로, 비어 있는 known_at만 채운다(측정용 가정)
    """
    from rag.retrieval_config import load_active_documents

    from agent.knowledge.r3_references import build

    build(R3_TEMPLATE, R3_REVIEWED, REFERENCE)  # 서버용 승인 판과 같은 방식
    basis = "측정용 가정(팀 정식 승인 아님): known_at = 선례 문서 known_at(공고 게시일)"
    active, digest = load_active_documents("R2")
    docs = {d["id"]: d["metadata"] for d in active}
    data = json.loads(R2_REVIEWED.read_text(encoding="utf-8"))
    if data["documents_sha256"] != digest:  # 해시를 고쳐 통과시키지 않는다. 담당자가 새 문서 판으로 다시 만든다
        print(f"R2: 원본 참고 정보가 다른 문서 판에 묶여 있어 건너뜀 ({R2_REVIEWED.name})")
        return
    for r in data["records"]:
        if r["review_status"] != "approved":
            r.update(review_status="approved", review_note=basis)
        r.update(known_at=docs[r["id"]]["known_at"], known_at_basis=basis)
    R2_REFERENCE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"R2: {len(data['records'])}건 → {R2_REFERENCE}")


def snapshot_order() -> dict[str, int]:
    from rag.retrieval_config import load_active_documents

    docs, _ = load_active_documents("R3")
    return {d["id"]: i for i, d in enumerate(docs)}


def r3_queries(pages) -> dict[str, str]:
    """R1 자격 근거를 질의 종류별로 묶어 조건별 질의를 만든다(정답 라벨 없음, 현재 공고 조항만)."""
    out: dict[str, list[str]] = {}
    for p in pages or []:
        text = p.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        for q in p.get("query_ids") or []:
            if q in R3_CONDITION_QUERIES:
                out.setdefault(q, []).append(text.strip())
    return {q: "\n".join(ts) for q, ts in out.items()}


def r3_condition_hits(pages, filters):
    """조건별로 검색해 순위대로 번갈아 합친다(같은 id는 한 번). 한 조건이라도 실패하면 그 오류를 남기고 나머지로 진행."""
    queries = r3_queries(pages)
    ranked, errors = [], []
    for q, text in queries.items():
        hits, err = r3_hits(text, filters, R3_PER_QUERY)
        ranked.append(hits)
        if err:
            errors.append({**err, "query": q})
    merged, seen = [], set()
    for rank in range(R3_PER_QUERY):
        for hits in ranked:
            if rank < len(hits) and hits[rank]["id"] not in seen and len(merged) < R3_TOTAL:
                seen.add(hits[rank]["id"])
                merged.append(hits[rank])
    return merged, errors or None, queries


def redo_r3() -> None:
    """준비된 공고의 R3 검색(r3·pool)만 다시 한다(질의 방식이나 참고 정보를 바꿨을 때)."""
    order = snapshot_order()
    for path in sorted((OUT / "prep").glob("*.pkl")):
        item = pickle.loads(path.read_bytes())
        item["pool"], item["pool_error"] = r3_hits("입찰 참가자격", item["filters"], 72)
        item["pool"].sort(key=lambda h: order[h["id"]])
        item["r3"], item["r3_error"], queries = r3_condition_hits(item["pages"], item["filters"])
        item["r3_query_len"] = {q: len(t) for q, t in queries.items()}
        path.write_bytes(pickle.dumps(item))
        log.info("[%s] R3 %d건%s (조건 질의 %s)", path.stem, len(item["r3"]), " (오류)" if item["r3_error"] else "",
                 item["r3_query_len"])


def prep() -> None:
    from agent.knowledge.leakage import target_filters

    answers = gold()
    order = snapshot_order()
    for bid in answers:
        path = OUT / "prep" / f"{bid}.pkl"
        if path.exists():
            continue
        req = build_request(bid)
        if req is None:
            log.warning("[%s] API에서 000차수 공고를 찾지 못함", bid)
            continue
        docs = parse_docs(req)
        filters = target_filters(mode=req.mode, bid_no=bid, posted_at=req.notice.posted_at)
        core = [d for d in docs if d.ok]
        pages, r1_error = r1_pages(req, docs, filters) if core else (None, None)
        hits, r3_error, query = r3_condition_hits(pages, filters)
        pool, pool_error = r3_hits("입찰 참가자격", filters, 72)
        pool.sort(key=lambda h: order[h["id"]])
        item = dict(request=req, docs=docs, filters=filters, pages=pages, r1_error=r1_error, r3=hits,
                    r3_error=r3_error, r3_query_len={q: len(t) for q, t in query.items()}, pool=pool, pool_error=pool_error)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pickle.dumps(item))
        log.info("[%s] 문서 %d(성공 %d) R1 %s R3 %d건%s 풀 %d건", bid, len(docs), len(core),
                 "실패" if r1_error else len(pages or []), len(hits), " (오류)" if r3_error else "", len(pool))


# ---------------------------------------------------------------- 실행

class RecordingRunner:
    """LLM 초안을 가드 전에 기록한다(진단용). 판정 경로는 바꾸지 않는다."""

    def __init__(self, inner):
        self.inner, self.drafts, self.restrictions = inner, [], []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def judge_eligibility(self, **kw):
        d = self.inner.judge_eligibility(**kw)
        self.drafts.append({"feedback": [f.key for f in kw.get("feedback") or []], **d.model_dump(mode="json")})
        return d

    def check_restrictions(self, **kw):
        d = self.inner.check_restrictions(**kw)
        self.restrictions.append({"groups": kw["groups"], **d.model_dump(mode="json")})
        return d


class CacheSource:
    """prep에서 공유 원문으로 파싱해 둔 문서를 그대로 준다(서버의 G2BDocumentSource 자리)."""

    def __init__(self, docs):
        self.by_id = {d.file_id: d for d in docs}

    def fetch(self, attachment):
        return self.by_id[attachment.file_id]


_STATES: dict = {}


def _capture_states(svc) -> None:
    """응답에 없는 검색 상태를 기록용으로 잡는다. 동시 실행에서 섞이지 않게 한 번만 감싸고 공고 번호로 나눠 둔다."""
    if getattr(svc.to_review_state, "captures", False):
        return
    original = svc.to_review_state

    def capture(state):
        _STATES[state["request"].notice_id] = state
        return original(state)
    capture.captures = True
    svc.to_review_state = capture


def run_graph(bid: str, rnd: int, item: dict, out: Path) -> None:
    """최종 시스템: 서버와 같은 analyze()를 끝까지 돌린다. 자격 판정은 결과의 eligibility로 채점한다."""
    import asyncio

    from langchain_core.callbacks import get_usage_metadata_callback

    import agent.service as svc
    from agent.service import GraphBidReviewAgent

    _capture_states(svc)
    with get_usage_metadata_callback() as cb:
        res = asyncio.run(GraphBidReviewAgent(doc_source=CacheSource(item["docs"])).analyze(item["request"]))
    if res.error and res.error.retryable:  # 한도·시간 초과 같은 일시 오류는 기록하지 않는다. 다시 돌리면 이 건만 돈다
        print(f"[graph {rnd}] {bid}: 일시 오류로 기록 안 함 ({res.error.code.value}: {res.error.message[:80]})", flush=True)
        return
    st = _STATES.pop(item["request"].notice_id, {})
    e = res.eligibility
    usage = {"input": sum(u.get("input_tokens", 0) for u in cb.usage_metadata.values()),
             "output": sum(u.get("output_tokens", 0) for u in cb.usage_metadata.values())}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".result.json").write_text(res.model_dump_json(indent=2), encoding="utf-8")
    out.write_text(json.dumps({
        "bid_no": bid, "condition": "graph", "round": rnd, "overall": e.overall.value if e else "FAILED", "usage": usage,
        "status": res.status.value, "stage": res.stage.value, "ai_opinion": res.ai_opinion.value if res.ai_opinion else None,
        "score": res.fit_summary.score if res.fit_summary else None,
        "error": res.error.message if res.error else None,
        "retrieval": {k: v.get("outcome") for k, v in st.get("retrieval_status", {}).items()},
        "r3_ids": [h.get("id") for h in st.get("r3_hits") or []],
        "r2_ids": [h.get("id") for h in st.get("r2_candidates") or []],
        "r2_query": st.get("r2_query"),
        "conditions": [{"item": c.item.value, "verdict": c.verdict.value} for c in e.conditions] if e else [],
        "reason": res.reason_summary,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[graph {rnd}] {bid}: {res.status.value} {e.overall.value if e else '-'} (입력 토큰 {usage['input']})", flush=True)


def run_one(bid: str, cond: str, rnd: int, tag: str = "") -> None:
    from langchain_core.callbacks import get_usage_metadata_callback

    from agent.agents.chain_runner import ChainAgentRunner
    from agent.flow.flow import FlowDeps, judge_eligibility
    from agent.knowledge.loader import get_knowledge
    from agent.sources.bid_results import FixtureBidResultSource

    out = OUT / "runs" / f"{tag}{cond}_{rnd}" / f"{bid}.json"
    if out.exists():
        return
    item = pickle.loads((OUT / "prep" / f"{bid}.pkl").read_bytes())
    if cond == "graph":
        return run_graph(bid, rnd, item, out)
    if cond == "crew":  # 기준선은 12-01에 잼(runs/crew_*). CrewAI는 12-03에 삭제
        raise SystemExit("crew 조건은 CrewAI 삭제로 다시 잴 수 없다. 저장된 runs/crew_*로 report만 가능")
    runner = RecordingRunner(ChainAgentRunner())
    deps = FlowDeps(runner=runner, doc_source=None, bid_source=FixtureBidResultSource(),  # 자격 판정만 재므로 개찰결과 불필요
                    knowledge=get_knowledge(), progress=lambda *_: None)
    precedents = {"crew": None, "nor1": None, "base": None, "pool": item["pool"], "r3": item["r3"]}[cond]
    pages = None if cond in ("crew", "nor1") else item["pages"]  # None = R1 없이 원본 키워드 방식
    with get_usage_metadata_callback() as cb:
        e, _, _ = judge_eligibility(deps, item["request"], item["docs"], [], qualification_pages=pages,
                                    precedents=precedents)
    usage = {"input": sum(u.get("input_tokens", 0) for u in cb.usage_metadata.values()),
             "output": sum(u.get("output_tokens", 0) for u in cb.usage_metadata.values())}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "bid_no": bid, "condition": cond, "round": rnd, "overall": e.overall.value, "usage": usage,
        "conditions": [{"item": c.item.value, "verdict": c.verdict.value} for c in e.conditions],
        "precedent_ids": [h["id"] for h in precedents] if precedents is not None else None,
        "reason": e.waiting_reason or e.early_exit_reason,
        "final": [{"item": c.item.value, "verdict": c.verdict.value,
                   "quote": c.evidence.quote if c.evidence else None} for c in e.conditions],
        "drafts": runner.drafts, "restrictions": runner.restrictions,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{cond} {rnd}] {bid}: {e.overall.value} (입력 토큰 {usage['input']})", flush=True)


def run(rounds: int, conds: tuple[str, ...] = CONDITIONS, workers: int = 6) -> None:
    if "graph" in conds:  # chromadb는 같은 경로의 첫 초기화가 여러 스레드에서 겹치면 깨진다 → 스레드 전에 한 번 연다
        from rag.common import chroma_client, chroma_path

        chroma_client(chroma_path("R1"))
    bids = sorted(p.stem for p in (OUT / "prep").glob("*.pkl"))
    jobs = [(b, c, r) for r in range(1, rounds + 1) for c in conds for b in bids]
    with ThreadPoolExecutor(workers) as ex:
        for f in [ex.submit(run_one, *j) for j in jobs]:
            try:
                f.result()
            except Exception as exc:  # noqa: BLE001 한 건 실패로 전체를 멈추지 않는다. 다시 실행하면 빠진 것만 돈다
                print(f"실패: {exc!r}", flush=True)


# ---------------------------------------------------------------- 채점

def report() -> None:
    answers = gold()
    rows = []
    for path in sorted(p for p in (OUT / "runs").glob("*/*.json")
                       if not p.parent.name.startswith("diag_") and not p.name.endswith(".result.json")):
        r = json.loads(path.read_text(encoding="utf-8"))
        r["gold"] = answers[r["bid_no"]]
        rows.append(r)
    with (OUT / "results.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["condition", "round", "bid_no", "gold", "overall", "correct", "input_tokens"])
        for r in rows:
            w.writerow([r["condition"], r["round"], r["bid_no"], r["gold"], r["overall"],
                        r["overall"] == expected(r["gold"]), r["usage"]["input"]])
    print("| 조건 | 회차 | 건수 | 정답 일치 | 불가 회수 | 가능→확인 필요 | 불가→가능(놓침) | 공고당 입력 토큰 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for cond in [c for c in ("crew", "nor1", "base", "pool", "r3", "graph") if any(r["condition"] == c for r in rows)]:
        for rnd in sorted({r["round"] for r in rows}):
            rs = [r for r in rows if r["condition"] == cond and r["round"] == rnd]
            if not rs:
                continue
            ok = sum(r["overall"] == expected(r["gold"]) for r in rs)
            no = [r for r in rs if r["gold"] == "불가"]
            yes = [r for r in rs if r["gold"] == "가능"]
            print(f"| {cond} | {rnd} | {len(rs)} | {ok}/{len(rs)} ({ok / len(rs):.0%}) "
                  f"| {sum(r['overall'] == 'INELIGIBLE' for r in no)}/{len(no)} "
                  f"| {sum(r['overall'] == 'NEEDS_CHECK' for r in yes)}/{len(yes)} "
                  f"| {sum(r['overall'] == 'ELIGIBLE' for r in no)} "
                  f"| {sum(r['usage']['input'] for r in rs) // len(rs):,} |")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    log.setLevel(logging.INFO)
    cmd = sys.argv[1]
    if cmd == "prep":
        prep()
    elif cmd == "refs":
        make_refs()
    elif cmd == "redo-r3":
        redo_r3()
    elif cmd == "run":
        run(int(sys.argv[2]), tuple(sys.argv[3].split(",")) if len(sys.argv) > 3 else CONDITIONS,
            int(sys.argv[4]) if len(sys.argv) > 4 else 6)
    elif cmd == "diag":  # diag <회차> <공고번호...>: r3 조건만, 초안 포함, runs/diag_r3_<n>/
        with ThreadPoolExecutor(4) as ex:
            list(ex.map(lambda j: run_one(*j, tag="diag_"),
                        [(b, "r3", r) for r in range(1, int(sys.argv[2]) + 1) for b in sys.argv[3:]]))
    elif cmd == "report":
        report()
