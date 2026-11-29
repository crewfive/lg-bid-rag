"""R1 조항 단위 청크 (확정 규칙: 지시문 '청크' 절 1~11, 보고서 3-4).

기준 구현은 experiments/r1_eval/chunker_final.py(C″ + 점 없는 숫자 머리 '+3' 완화)다. 그 파일과 그것이 쓰는
experiments/chunk_check/chunker.py(A)·chunker_b.py(B)에서 필요한 부분만 이 파일 하나로 옮겼고, 동작은 바꾸지 않았다.

- 정리(쪽 번호 줄·구분선 지우기, PDF 줄 잇기, 머리 기호만 있는 줄 합치기)는 색인과 경계 판단에만 쓴다.
  청크 `text`는 원문 줄 그대로다.
- 단계는 고정 순서(Ⅰ > 제N장 > 제N조 > 1. > N-M > 가. > 1) > 가) > (1) > (가)), ①만 문서 안 위치로 정한다.
- 800자를 넘으면 문단 → 줄 경계에서 나누고, 300자 미만은 바로 위 조항이 같은 다음 조항과 합친다(800자 이내).
  합친 청크의 section_path는 머리들을 " | "로 잇는다.
- 한글(hwp/hwpx) 구간(chunk) 문서는 document_reader의 3000자 구간·300자 겹침을 한 번만 남기고 잇는다.
  구간 시작 위치는 (n-1)×2700으로 계산한다. 마지막을 뺀 구간이 정확히 3000자가 아니면 그 문서만 겹침 제거를
  건너뛰고(겹친 채로 청크) WARNING을 남긴다.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

MAX_CHARS, MIN_CHARS = 800, 300
HWP_CHUNK_SIZE, HWP_OVERLAP = 3000, 300  # app/services/document_reader._split_text_chunks 기본값

# ---------------------------------------------------------------- 정리 / 머리 기호 (chunker.py A)

PAGE_NO_RE = re.compile(r"^\s*(?:[-–—]\s*\d{1,4}\s*[-–—]|\d{1,4}\s*/\s*\d{1,4}|-\s*\d{1,4}\s*/\s*\d{1,4}\s*-)\s*$")
BARE_NUM_RE = re.compile(r"^\s*\d{1,4}\s*$")
RULE_RE = re.compile(r"^\s*[-=_─━—–·•.]{3,}\s*$")
SENT_END_RE = re.compile(r"(다\.|다|함\.?|음\.?|임\.?|됨\.?|[.:;?!。])\s*$")

ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ"
KO = "가나다라마바사아자차카타파하"
HEAD_PATTERNS = [
    ("Ⅰ", re.compile(rf"^[{ROMAN}](?:\.|\s|$)")),
    ("제1장", re.compile(r"^제\s*\d{1,3}\s*장")),
    ("제1조", re.compile(r"^제\s*\d{1,3}\s*조")),
    ("1-1", re.compile(r"^\d{1,2}-\d{1,2}(?![\d-])")),
    ("1.", re.compile(r"^\d{1,2}\.(?!\d)")),
    ("1)", re.compile(r"^\d{1,2}\)")),
    ("(1)", re.compile(r"^\(\d{1,2}\)")),
    ("1 ", re.compile(r"^\d{1,2}\s+(?=\S)")),
    ("가.", re.compile(rf"^[{KO}]\.(?!\d)")),
    ("가)", re.compile(rf"^[{KO}]\)")),
    ("(가)", re.compile(rf"^\([{KO}]\)")),
    ("①", re.compile(r"^[①-⑳]")),
]

# ---------------------------------------------------------------- B 변경 (chunker_b.py)

UNITS = "대식명개건부회년월일원"
BULLET_RE = re.compile(r"^\s*[□○ㅇ\-▪※·•]")
B_END_RE = re.compile(r"(다\.|함|음|:)\s*$")
# '1 '을 뺀 머리 기호만 있는 줄
HEAD_ONLY_B = re.compile(
    rf"^\s*(?:[{ROMAN}]\.?|제\s*\d{{1,3}}\s*[장조]|\d{{1,2}}-\d{{1,2}}\.?|\d{{1,2}}[.)]|\(\d{{1,2}}\)|[{KO}][.)]|\([{KO}]\)|[①-⑳])\s*$"
)
NUM_SPACE_OK = re.compile(rf"^\d{{1,2}}\s+(?![{UNITS}\d])[가-힣]{{2,}}")

# ---------------------------------------------------------------- C″ + 최종 (chunker_final.py)

LEVELS_C = {"Ⅰ": 0, "제1장": 1, "제1조": 2, "1.": 3, "1 ": 3, "1-1": 4, "가.": 5,
            "1)": 6, "가)": 7, "(1)": 8, "(가)": 9, "①": 10}
BARE_NUM = re.compile(r"^\d{1,2}$")
UNIT_START = re.compile(rf"^[{UNITS}](?:$|[\s\d])")
BARE_NUM_STEP = 3  # 점 없는 숫자 머리: 1이거나 앞 번호보다 크고 +3 이내


@dataclass
class Line:
    raw: str
    ps: int
    pe: int


@dataclass
class Para:
    lo: int
    hi: int
    clean: str
    joined: bool = False
    kind: str | None = None


@dataclass
class Piece:
    paras: list[Para]
    path: list[str]

    @property
    def lo(self):
        return self.paras[0].lo

    @property
    def hi(self):
        return self.paras[-1].hi


@dataclass
class Chunk:
    id: str
    text: str          # 원문 줄 그대로 (인용 대조·검색 결과용)
    index_text: str    # 임베딩·BM25용 (조항 제목 접두어 포함)
    metadata: dict = field(default_factory=dict)


def head_kind(clean: str) -> str | None:
    s = clean.lstrip()
    for kind, rx in HEAD_PATTERNS:
        if rx.match(s):
            return kind
    return None


def title_of(p: Para) -> str:
    t = re.sub(r"\s+", " ", p.clean).strip()
    return t if len(t) <= 40 else t[:40] + "…"


def raw_text(lines, lo, hi):
    return "\n".join(l.raw for l in lines[lo:hi + 1])


def split_long(u: Piece, lines) -> list[Piece]:
    if len(raw_text(lines, u.lo, u.hi)) <= MAX_CHARS:
        return [u]
    out, buf = [], []
    for p in u.paras:
        cand = buf + [p]
        if buf and len(raw_text(lines, cand[0].lo, cand[-1].hi)) > MAX_CHARS:
            out.append(Piece(buf, u.path))
            buf = [p]
        else:
            buf = cand
    if buf:
        out.append(Piece(buf, u.path))
    return out


def can_merge(cur: Piece, nxt: Piece) -> bool:
    parent = cur.path[:-1]
    if nxt.path[: len(parent)] != parent:
        return False
    if not parent:
        return bool(cur.path) and nxt.path[: len(cur.path)] == cur.path
    return True


def split_long_b(u: Piece, lines) -> list[Piece]:
    """문단 경계에서 나누고, 그래도 800자를 넘는 문단은 원문 줄 경계에서 나눈다."""
    def by_lines(p: Para) -> list[Para]:
        return [Para(i, i, lines[i].raw.strip()) for i in range(p.lo, p.hi + 1) if lines[i].raw.strip()] or [p]

    paras = []
    for p in u.paras:
        paras.extend(by_lines(p) if len(raw_text(lines, p.lo, p.hi)) > MAX_CHARS else [p])
    # 첫 문단(머리)의 kind 유지
    if u.paras and paras and paras[0].lo == u.paras[0].lo:
        paras[0].kind = u.paras[0].kind
    return split_long(Piece(paras, u.path), lines)


def merged_path(group: list[Piece]) -> str:
    if len(group) == 1:
        return " > ".join(group[0].path)
    prefix = list(group[0].path)
    for g in group[1:]:  # 앞에서부터 같은 부분(공통 상위)
        k = 0
        while k < min(len(prefix), len(g.path)) and prefix[k] == g.path[k]:
            k += 1
        prefix = prefix[:k]
    heads = []
    for g in group:
        rel = g.path[len(prefix):]
        if rel and rel[-1] not in heads:
            heads.append(rel[-1])
    base = " > ".join(prefix)
    tail = " | ".join(heads)
    return f"{base} > {tail}" if base and tail else (base or tail)


def merge_short_b(pieces: list[Piece], lines) -> list[tuple[Piece, str]]:
    out, i = [], 0
    while i < len(pieces):
        group = [pieces[i]]
        cur = Piece(list(pieces[i].paras), list(pieces[i].path))
        while (
            i + 1 < len(pieces)
            and len(raw_text(lines, cur.lo, cur.hi)) < MIN_CHARS
            and can_merge(cur, pieces[i + 1])
            and len(raw_text(lines, cur.lo, pieces[i + 1].hi)) <= MAX_CHARS
        ):
            group.append(pieces[i + 1])
            cur = Piece(cur.paras + pieces[i + 1].paras, cur.path)
            i += 1
        out.append((cur, merged_path(group)))
        i += 1
    return out


def title_line_ok(nxt: str) -> tuple[bool, str]:
    """숫자만 있는 줄 다음 줄이 제목인지. (가능 여부, 이유)"""
    s = nxt.strip()
    if UNIT_START.match(s):
        return False, "다음 줄이 단위어"
    if not re.match(r"^[가-힣]", s):
        return False, "다음 줄이 한글로 시작하지 않음"
    if len(re.sub(r"\s", "", s)) < 4:
        return False, "다음 줄 제목이 4자 미만"
    return True, ""


def _next_real(lines, drop, start):
    return next((k for k in range(start, len(lines)) if not drop[k]), None)


def head_kind_c(clean: str) -> str | None:
    s = clean.lstrip()
    k = head_kind(s)
    if k == "1 " and not NUM_SPACE_OK.match(s):
        return None
    return k


def clean_paras_c(lines: list[Line], is_pdf: bool):
    drop = [False] * len(lines)
    for i, ln in enumerate(lines):
        if PAGE_NO_RE.match(ln.raw) or RULE_RE.match(ln.raw) or not ln.raw.strip():
            drop[i] = True
        elif is_pdf and BARE_NUM_RE.match(ln.raw):
            first = i == 0 or lines[i - 1].ps != ln.ps
            last = i == len(lines) - 1 or lines[i + 1].ps != ln.ps
            drop[i] = first or last
    paras: list[Para] = []
    bare_log = []  # (숫자 줄, 다음 줄, 합침 여부, 이유)
    pending: Para | None = None
    consumed: set[int] = set()
    after_rule = False  # 바로 앞에 구분선이 있었는지
    last_bare = None    # 바로 앞에 인정된 점 없는 숫자 머리 번호
    for i, ln in enumerate(lines):
        if i in consumed:
            continue
        if drop[i]:
            if paras:
                paras[-1].hi = i
            if RULE_RE.match(ln.raw):
                after_rule = True
            continue
        s = ln.raw.strip()
        if pending is not None:
            pending.clean += " " + s
            pending.hi = i
            paras.append(pending)
            pending = None
            after_rule = False
            continue
        if BARE_NUM.match(s):
            j = _next_real(lines, drop, i + 1)
            if j is not None:
                nxt = lines[j].raw.strip()
                ok, why = title_line_ok(nxt)
                if ok and head_kind(nxt) is not None:
                    ok, why = False, "다음 줄이 머리 기호로 시작"
                if ok:  # 숫자 줄 → 제목 줄 → 또 숫자 줄이면 표 행
                    k = _next_real(lines, drop, j + 1)
                    if k is not None and BARE_NUM.match(lines[k].raw.strip()):
                        ok, why = False, "표 행(제목 다음 줄이 또 숫자 줄)"
                if ok and head_kind_c(s + " " + nxt) is not None:  # 실제로 머리가 될 때만 번호 검사
                    n = int(s)
                    if not (n == 1 or (last_bare is not None and last_bare < n <= last_bare + BARE_NUM_STEP)):
                        ok, why = False, f"번호 조건 아님(앞 {last_bare}, 이번 {n})"
                    else:
                        last_bare = n
                bare_log.append((s, nxt[:40], ok, why))
                if ok:
                    paras.append(Para(i, j, s + " " + nxt))
                    consumed.add(j)
                    after_rule = False
                    continue
            # 합치지 않은 숫자 줄은 일반 줄로 아래 처리(줄 잇기 대상)
        elif HEAD_ONLY_B.match(s):  # 숫자만 있는 줄을 뺀 '머리 기호만 있는 줄'은 다음 줄과 합침
            pending = Para(i, i, s)
            after_rule = False
            continue
        prev_is_head = bool(paras) and head_kind_c(paras[-1].clean) is not None and not paras[-1].joined
        # 머리 줄 뒤 잇기 멈춤은 '30자 이하(공백 제외)' 머리일 때만. 다음 줄이 구분선인 경우는 after_rule이 막는다.
        prev_short_head = prev_is_head and len(re.sub(r"\s", "", paras[-1].clean)) <= 30
        if (
            is_pdf and paras
            and not after_rule
            and not prev_short_head
            and head_kind(s) is None
            and not BULLET_RE.match(s)
            and not SENT_END_RE.search(paras[-1].clean)
            and not B_END_RE.search(paras[-1].clean)
        ):
            paras[-1].clean += " " + s
            paras[-1].hi = i
            paras[-1].joined = True
            continue
        paras.append(Para(i, i, s))
        after_rule = False
    if pending is not None:
        paras.append(pending)
    for p in paras:
        p.kind = head_kind_c(p.clean)
    return paras, bare_log


def sections_c(paras: list[Para]):
    units: list[Piece] = []
    stack: list[tuple[float, str, str]] = []  # (단계, 제목, 기호 종류)
    cur: Piece | None = None
    for p in paras:
        if p.kind:
            if p.kind == "①":  # 등장에 따라 단계 결정
                idx = next((i for i in range(len(stack) - 1, -1, -1) if stack[i][2] == "①"), None)
                if idx is not None:
                    lv = stack[idx][0]  # 같은 묶음의 ①② … → 형제
                else:
                    lv = (stack[-1][0] + 0.5) if stack else 0.5  # 지금 가장 안쪽 머리의 바로 아래
            else:
                lv = LEVELS_C[p.kind]
            while stack and stack[-1][0] >= lv:
                stack.pop()
            stack.append((lv, title_of(p), p.kind))
            cur = Piece([p], [t for _, t, _ in stack])
            units.append(cur)
        else:
            if cur is None:
                cur = Piece([], [])
                units.append(cur)
            cur.paras.append(p)
    return [u for u in units if u.paras]


# ---------------------------------------------------------------- 문서 → 줄

def _hwp_units_with_offsets(pages: list[tuple[int, str]]) -> list[dict] | None:
    """구간(chunk) 문서의 구간 시작·끝 위치. (n-1)×2700으로 계산한다.
    마지막을 뺀 구간이 정확히 3000자가 아니면 None (겹침 위치를 알 수 없음)."""
    step = HWP_CHUNK_SIZE - HWP_OVERLAP
    units = []
    for idx, (no, text) in enumerate(pages):
        if idx < len(pages) - 1 and len(text) != HWP_CHUNK_SIZE:
            return None
        start = (no - 1) * step
        units.append({"unit_no": no, "start_char": start, "end_char": start + len(text), "text": text})
    return units


def rebuild_hwp(units: list[dict]) -> str:
    """구간 겹침을 한 번만 남기고 이어 붙인다 (start_char/end_char 사용)."""
    out, covered = [], 0
    for u in units:
        s = u["start_char"]
        out.append(u["text"][max(0, covered - s):])
        covered = u["end_char"]
    return "".join(out)


def _page_lines(pages: list[tuple[int, str]]) -> list[Line]:
    lines: list[Line] = []
    for no, text in pages:
        for ln in text.split("\n"):
            lines.append(Line(ln, no, no))
    return lines


def doc_lines(unit: str, pages: list[tuple[int, str]], name: str = "") -> list[Line]:
    """unit: "page"(실제 쪽) | "chunk"(한글 구간). pages: (번호, 원문) 목록."""
    if unit != "chunk":
        return _page_lines(pages)
    units = _hwp_units_with_offsets(pages)
    if units is None:
        log.warning("구간 길이가 3000자가 아닌 구간이 있어 겹침 제거를 건너뜀(겹친 채로 청크): %s", name)
        return _page_lines(pages)
    # 겹침을 뺀 원문 위에서 줄을 만들고, 글자 위치로 구간 번호를 찾는다
    text = rebuild_hwp(units)
    starts = [u["start_char"] for u in units]
    numbers = [u["unit_no"] for u in units]

    def owner(off: int) -> int:  # 그 글자를 포함하는 구간 중 가장 뒤 구간(겹침 구간은 뒤 구간 몫)
        n = numbers[0]
        for s, no in zip(starts, numbers):
            if s <= off:
                n = no
        return n

    lines = []
    off = 0
    for ln in text.split("\n"):
        end = off + max(len(ln), 1) - 1
        lines.append(Line(ln, owner(off), owner(end)))
        off += len(ln) + 1
    return lines


# ---------------------------------------------------------------- 청크

def chunk_pages(*, bid_no: str, bid_ord: str, file_id: str, kind: str, is_pdf: bool, unit: str,
                pages: list[tuple[int, str]], name: str = "") -> list[Chunk]:
    lines = doc_lines(unit, pages, name)
    paras, _ = clean_paras_c(lines, is_pdf)
    units = sections_c(paras)
    pieces = [pc for u in units for pc in split_long_b(u, lines)]
    merged = merge_short_b(pieces, lines)
    chunks = []
    for n, (pc, path) in enumerate(merged, 1):
        text = raw_text(lines, pc.lo, pc.hi)
        body = "\n".join(p.clean for p in pc.paras)
        starts_with_title = pc.paras[0].kind is not None and pc.path and title_of(pc.paras[0]) == pc.path[-1]
        index_text = body if (not path or (starts_with_title and len(pc.path) == 1)) else f"[{path}]\n{body}"
        meta = {
            "bid_no": bid_no, "bid_ord": bid_ord, "file_id": file_id, "kind": kind,
            "page_start": min(l.ps for l in lines[pc.lo:pc.hi + 1]),
            "page_end": max(l.pe for l in lines[pc.lo:pc.hi + 1]),
            "section_path": path, "is_table": False, "text_type": "source",
        }
        chunks.append(Chunk(f"{bid_no}:{bid_ord}:{file_id}:{n}", text, index_text, meta))
    return chunks


def is_pdf_document(doc) -> bool:
    """판별된 형식(ParsedDocument.fmt)이 pdf인지. fmt가 없으면(이전 공급자) 파일 이름 확장자로 본다."""
    fmt = getattr(doc, "fmt", None)
    if fmt:
        return fmt == "pdf"
    return doc.file_name.lower().endswith(".pdf")


def chunk_document(doc, *, bid_no: str, bid_ord: str) -> list[Chunk]:
    """ParsedDocument 하나를 청크로. 읽기 실패 문서는 빈 목록."""
    if not doc.ok:
        return []
    kind = doc.kind.value if hasattr(doc.kind, "value") else str(doc.kind)
    pages = [(p.page, p.text) for p in doc.pages]
    return chunk_pages(bid_no=bid_no, bid_ord=bid_ord, file_id=doc.file_id, kind=kind,
                       is_pdf=is_pdf_document(doc), unit=doc.unit, pages=pages, name=doc.file_name)
