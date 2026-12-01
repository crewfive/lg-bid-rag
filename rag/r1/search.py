"""R1 검색: 분석 대상 공고 원문에서 하이브리드 검색(Chroma 임베딩 + BM25, RRF k=60) (그래프 연동 계약 3-12).

기준 구현(동작을 바꾸지 않고 옮김):
- 하이브리드 검색: experiments/r1_eval/run.py `hybrid`
- qualification_evidence: experiments/r1_eval/run_v2.py `interleave`(상위 5) + r1_judge 정렬
- rfp_context: experiments/r1_rfp/measure1.py `r1_input`의 채우기(fill) + rfp_agent.py의 글 조립

공통 규칙:
- 범위는 분석 중인 (bid_no, bid_ord)만. 자격·RFP 검색은 NOTICE_DOC·RFP만 보고, 그 차수에 NOTICE_DOC이 없을 때만 ETC까지.
- 색인은 계속 쌓이므로 (공고, 차수)만으로 찾으면 이번 분석에 없는 파일(이후 등록된 rfp_info, 옛 prev_rfp)이 섞인다.
  그래서 넘겨받은 문서(docs, 도구는 file_ids)의 file_id로 범위를 좁힌다. None이면 좁히지 않고 WARNING을 남긴다.
- 설정 INCLUDE_RFP_INFO가 꺼져 있으면 제안요청정보(file_id가 rfp_info로 시작)를 모두 뺀다.
- R1은 누출 필터(known_at, business_group_id)를 쓰지 않는다. filters는 validate_filters로 입력만 검증한다
  (예외: 평가 모드에서도 target_business_group_id는 요구하지 않는다. _validate_filters 참고).
- 0건은 []·"", 실패는 RetrievalError(source="R1"). 함수 안에서 재시도하지 않는다.
- 비었거나 공백뿐인 질의는 임베딩하지 않고 0건으로 본다(OpenAI는 빈 입력에 400을 낸다).
- BM25는 검색할 때 필터를 통과한 청크의 metadata `index_text`로 만든다.
"""

from __future__ import annotations

import logging
import re

from rag.common.config import EMBEDDING_MODEL, chroma_path, make_embedding_client, rrf
from rag.common.errors import RetrievalError, from_exception
from rag.common.leakage import validate_filters

from .index import COLLECTION
from .queries import (
    DOCUMENT_SEARCH_TOP_K,
    QUALIFICATION_CHAR_CAP,
    QUALIFICATION_QUERIES,
    QUALIFICATION_TOP_K,
    RANK_DEPTH,
    RFP_CHAR_LIMIT,
    RFP_QUERIES,
)

log = logging.getLogger(__name__)

SOURCE = "R1"
_KIWI = None


# ---------------------------------------------------------------- 공용

def _kiwi():
    global _KIWI
    if _KIWI is None:
        from kiwipiepy import Kiwi

        _KIWI = Kiwi()
    return _KIWI


def tokens(text: str) -> list[str]:
    """BM25 토큰: 체언·용언·수식언·접사(N V M X)와 외국어·한자·숫자(SL SH SN)."""
    return [t.form for t in _kiwi().tokenize(text) if t.tag[0] in "NVMX" or t.tag in ("SL", "SH", "SN")]


def _validate_filters(filters: dict) -> None:
    """R1 입력 검증. 공통 validate_filters와 같되, 평가 모드에서도 target_business_group_id를 요구하지 않는다.
    R1은 누출 필터(사업 그룹)를 쓰지 않고, Agent 문서 검색 도구는 request에 이 값이 없어 넘길 수 없기 때문이다(3-12).
    값이 있으면 공통 규칙대로 형식을 검사한다. rag/common은 바꾸지 않는다."""
    if isinstance(filters, dict) and filters.get("mode") == "EVALUATION" and not filters.get("target_business_group_id"):
        filters = {**filters, "target_business_group_id": "(R1은 쓰지 않음)"}
    validate_filters(filters, SOURCE)


def _include_rfp_info() -> bool:
    from agent.config import get_settings

    return get_settings().include_rfp_info


def _collection():
    path = chroma_path(SOURCE)
    try:
        import chromadb

        return chromadb.PersistentClient(path=str(path)).get_collection(COLLECTION)
    except RetrievalError:
        raise
    except Exception as e:  # noqa: BLE001  컬렉션 없음 → config_error
        raise from_exception(e, SOURCE) from e


def _warn_no_scope(func: str, bid_no: str, bid_ord: str) -> None:
    log.warning("R1 검색 %s/%s %s: docs 없이 호출 — 검색 범위가 색인 전체(평가 모드 누출 위험)", bid_no, bid_ord, func)


def _ok_file_ids(docs) -> list[str] | None:
    """넘겨받은 문서 중 읽기에 성공한 문서의 file_id. docs가 None이면 None(범위를 좁히지 않음)."""
    return None if docs is None else [d.file_id for d in docs if d.ok]


def _allowed_file_ids(col, bid_no: str, bid_ord: str, file_ids: list[str] | None) -> list[str] | None:
    """검색할 file_id 목록(None = 제한 없음). INCLUDE_RFP_INFO가 꺼져 있으면 rfp_info로 시작하는 file_id를 모두 뺀다.
    Chroma where에는 '~로 시작' 조건이 없어, file_ids가 None이면 그 차수에 색인된 file_id를 읽어 정한다."""
    if _include_rfp_info():
        return file_ids
    if file_ids is None:
        try:
            got = col.get(where=_where(bid_no, bid_ord, None), include=["metadatas"])
        except Exception as e:  # noqa: BLE001
            raise from_exception(e, SOURCE) from e
        file_ids = sorted({m["file_id"] for m in got["metadatas"]})
    return [f for f in file_ids if not f.startswith("rfp_info")]


def _where(bid_no: str, bid_ord: str, kinds: list[str] | None, file_ids: list[str] | None = None) -> dict:
    """file_ids: None이면 조건 없음, 빈 목록이면 0건(_allowed_file_ids 결과를 넘긴다)."""
    conds = [{"bid_no": {"$eq": bid_no}}, {"bid_ord": {"$eq": bid_ord}}]
    if kinds:
        conds.append({"kind": {"$in": kinds}})
    if file_ids is not None:
        # Chroma는 빈 $in을 오류로 본다. 조건을 빼면 전체를 보게 되므로, 없는 file_id("")로 0건이 되게 한다
        conds.append({"file_id": {"$in": list(file_ids) or [""]}})
    return {"$and": conds}


def _scope_kinds(col, bid_no: str, bid_ord: str, file_ids: list[str] | None = None) -> list[str]:
    """NOTICE_DOC·RFP. 그 차수(file_ids가 있으면 그 파일들)에 NOTICE_DOC이 하나도 없을 때만 ETC까지."""
    try:
        got = col.get(where=_where(bid_no, bid_ord, ["NOTICE_DOC"], file_ids), limit=1, include=[])
    except Exception as e:  # noqa: BLE001
        raise from_exception(e, SOURCE) from e
    return ["NOTICE_DOC", "RFP"] if got["ids"] else ["NOTICE_DOC", "RFP", "ETC"]


def _embed(client, texts: list[str]) -> list[list[float]]:
    try:
        client = client if client is not None else make_embedding_client()
        r = client.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    except Exception as e:  # noqa: BLE001  429→rate_limit, 5xx→server_error, 키 없음·401→config_error
        raise from_exception(e, SOURCE) from e
    return [x.embedding for x in r.data]


class _Scope:
    """필터를 통과한 청크(후보)와 그 BM25 색인. 같은 범위의 질의 여러 개가 같이 쓴다."""

    def __init__(self, col, where: dict):
        self.col, self.where = col, where
        try:
            got = col.get(where=where, include=["metadatas", "documents"])
        except Exception as e:  # noqa: BLE001
            raise from_exception(e, SOURCE) from e
        self.ids = got["ids"]
        self.meta = dict(zip(got["ids"], got["metadatas"]))
        self.text = dict(zip(got["ids"], got["documents"]))
        self._bm25 = None

    def bm25(self):
        if self._bm25 is None:
            from rank_bm25 import BM25Okapi

            corpus = [tokens(self.meta[i].get("index_text") or self.text[i] or " ") for i in self.ids]
            self._bm25 = BM25Okapi(corpus)
        return self._bm25

    def hybrid(self, keywords: str, qemb: list[float], depth: int = RANK_DEPTH) -> list[str]:
        """임베딩 순위와 BM25 순위(점수 0 초과만)를 RRF(k=60)로 합친 청크 id 목록."""
        if not self.ids:
            return []
        n = min(len(self.ids), max(depth, 50))
        try:
            vr = self.col.query(query_embeddings=[qemb], n_results=n, where=self.where, include=[])
        except Exception as e:  # noqa: BLE001
            raise from_exception(e, SOURCE) from e
        vec_rank = vr["ids"][0]
        sc = self.bm25().get_scores(tokens(keywords))
        bm_rank = [self.ids[i] for i in sorted(range(len(self.ids)), key=lambda i: -sc[i]) if sc[i] > 0][:n]
        return [cid for cid, _ in rrf([vec_rank, bm_rank])]


def _ranks(scope: _Scope, queries: list[dict], embed_client) -> dict[str, list[str]]:
    if not scope.ids:
        return {q["id"]: [] for q in queries}
    out = {q["id"]: [] for q in queries}
    todo = [q for q in queries if q["text"].strip()]
    if todo:
        for q, e in zip(todo, _embed(embed_client, [q["text"] for q in todo])):
            out[q["id"]] = scope.hybrid(q["keywords"], e)
    return out


# ---------------------------------------------------------------- 자격 판정 근거

def qualification_evidence(bid_no: str, bid_ord: str, filters: dict, *, docs=None, embed_client=None) -> list[dict]:
    """원본 find_qualification_pages 반환 형식 {file_id, file_name, kind, page, text} + section_path, query_ids.

    Q1~Q6 각각 하이브리드 상위 5 → 순위별로 번갈아 합치며 중복 제거 → 합계 19,845자 상한(넘치면 교차 순위가
    가장 낮은 청크부터 뺌) → 원본처럼 (file_id 문자열, page) 순 정렬. page = 청크의 page_start, text = 청크 원문.
    query_ids는 그 청크가 상위 5에 들어간 질의 목록. 0건은 [].
    docs: 이번 분석의 ParsedDocument 목록. 주면 그중 ok인 문서의 file_id만 본다(노드는 항상 넘긴다). None이면 좁히지 않는다.
    """
    _validate_filters(filters)
    if docs is None:
        _warn_no_scope("qualification_evidence", bid_no, bid_ord)
    col = _collection()
    file_ids = _allowed_file_ids(col, bid_no, bid_ord, _ok_file_ids(docs))
    scope = _Scope(col, _where(bid_no, bid_ord, _scope_kinds(col, bid_no, bid_ord, file_ids), file_ids))
    ranks = _ranks(scope, QUALIFICATION_QUERIES, embed_client)
    top = {qid: lst[:QUALIFICATION_TOP_K] for qid, lst in ranks.items()}

    picked: list[str] = []
    seen: set[str] = set()
    for rnk in range(QUALIFICATION_TOP_K):  # 순위별로 질의를 번갈아 (experiments interleave와 같은 순서)
        for q in QUALIFICATION_QUERIES:
            lst = top[q["id"]]
            if rnk < len(lst) and lst[rnk] not in seen:
                picked.append(lst[rnk])
                seen.add(lst[rnk])
    while picked and sum(len(scope.text[c]) for c in picked) > QUALIFICATION_CHAR_CAP:
        picked.pop()  # 교차 순위가 가장 낮은 청크부터 뺀다

    rows = []
    for c in picked:
        m = scope.meta[c]
        rows.append({"file_id": m["file_id"], "file_name": m.get("file_name", ""), "kind": m["kind"],
                     "page": m["page_start"], "text": scope.text[c], "section_path": m.get("section_path", ""),
                     "query_ids": [q["id"] for q in QUALIFICATION_QUERIES if c in top[q["id"]]], "chunk_id": c})
    rows.sort(key=lambda r: (r["file_id"], r["page"]))
    for r in rows:
        r.pop("chunk_id")
    return rows


# ---------------------------------------------------------------- 제안요청서 분석 입력

def _fid_key(fid: str):
    m = re.fullmatch(r"f(\d+)", fid)
    return (0, int(m.group(1))) if m else (1, fid)


def rfp_context(bid_no: str, bid_ord: str, filters: dict, *, docs, embed_client=None) -> str:
    """원본 documents_text 대체. docs는 원본 Requirements Agent에 넘기던 ParsedDocument 목록(정렬은 호출하는 쪽, 그대로 쓴다).

    - 검색 범위는 docs 중 ok인 문서의 file_id만.
    - documents_text(docs) 전체가 40,000자 이하면 그대로 돌려준다(검색·임베딩 없음).
    - 넘으면 RFP 칸별 질의 5개를 1위 줄부터 번갈아 넣어 40,000자까지 채운다(질의당 50위까지, 이미 넣은 청크와
      40,000자를 넘기는 청크는 건너뛰고 계속). 고른 청크는 (f번호 순, page_start) 순으로 원본과 같은 블록
      `### 파일 (file_id=…, kind) p.N|구간 N` + 원문으로 이어 붙인다. 0건은 "".
    - 알려진 차이: 채울 때 블록 길이는 실험(measure1)처럼 쪽 표시를 항상 "구간 N"으로 세어 계산한다. 실제 글의 PDF는
      "p.N"이라 PDF는 길이 계산이 1~2자 다를 수 있다.
    """
    from agent.agents.base import documents_text

    _validate_filters(filters)
    full = documents_text(docs, limit=10 ** 12)
    if len(full) <= RFP_CHAR_LIMIT:
        return full

    col = _collection()
    file_ids = _allowed_file_ids(col, bid_no, bid_ord, _ok_file_ids(docs))
    scope = _Scope(col, _where(bid_no, bid_ord, _scope_kinds(col, bid_no, bid_ord, file_ids), file_ids))
    ranks = _ranks(scope, RFP_QUERIES, embed_client)
    by_fid = {d.file_id: d for d in docs}

    def name_of(c):
        d = by_fid.get(scope.meta[c]["file_id"])
        return d.file_name if d else scope.meta[c].get("file_name", "")

    def block_len(c):  # measure1.r1_input과 같은 계산 (항상 "구간 N")
        m = scope.meta[c]
        return len(f"### {name_of(c)} (file_id={m['file_id']}, {m['kind']}) 구간 {m['page_start']}\n{scope.text[c]}") + 2

    fill, used, seen = [], 0, set()
    for rnk in range(RANK_DEPTH):
        for q in RFP_QUERIES:
            lst = ranks[q["id"]]
            if rnk >= len(lst) or lst[rnk] in seen:
                continue
            L = block_len(lst[rnk])
            if used + L > RFP_CHAR_LIMIT:
                continue
            fill.append(lst[rnk])
            seen.add(lst[rnk])
            used += L

    blocks = []
    for c in sorted(fill, key=lambda c: (_fid_key(scope.meta[c]["file_id"]), scope.meta[c]["page_start"])):
        m = scope.meta[c]
        d = by_fid.get(m["file_id"])
        label = d.unit_label(m["page_start"]) if d else f"구간 {m['page_start']}"
        kind = d.kind.value if d else m["kind"]
        blocks.append(f"### {name_of(c)} (file_id={m['file_id']}, {kind}) {label}\n{scope.text[c]}")
    return "\n\n".join(blocks)


# ---------------------------------------------------------------- Agent 문서 검색 도구

def search_documents(query: str, bid_no: str, bid_ord: str, filters: dict, top_k: int = DOCUMENT_SEARCH_TOP_K,
                     *, kind: str | None = None, file_ids: list[str] | None = None, embed_client=None) -> list[dict]:
    """원본 search_documents와 같은 모양 [{file_id, file_name, kind, page, text}]. Agent 질의 그대로 하이브리드 상위 top_k.

    범위는 분석 중인 (bid_no, bid_ord)의 모든 kind. 원본 Agent 도구가 LLM에게 file_kind(NOTICE_DOC/RFP)를 받으므로
    kind를 주면 그 kind만 본다. 하이브리드 순위 순서 그대로 돌려준다. 0건은 [].
    file_ids를 주면 그 파일만 본다(도구가 받은 docs로 만든다). None이면 좁히지 않는다.
    """
    _validate_filters(filters)
    if file_ids is None:
        _warn_no_scope("search_documents", bid_no, bid_ord)
    col = _collection()
    allowed = _allowed_file_ids(col, bid_no, bid_ord, file_ids)
    scope = _Scope(col, _where(bid_no, bid_ord, [kind] if kind else None, allowed))
    if not scope.ids or not query.strip():
        return []
    ranked = scope.hybrid(query, _embed(embed_client, [query])[0])[:top_k]
    return [{"file_id": scope.meta[c]["file_id"], "file_name": scope.meta[c].get("file_name", ""),
             "kind": scope.meta[c]["kind"], "page": scope.meta[c]["page_start"], "text": scope.text[c]} for c in ranked]
