"""인용 대조: Agent가 낸 인용 문장이 원문 해당 쪽에 실제로 있는지 문자열로 확인한다."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from agent.sources.documents import ParsedDocument

# 비교에서 지우는 문자: 공백, 따옴표·괄호류, 가운뎃점류 (ㆍ는 NFKC 후 ᆞ가 됨),
# 사용자 영역 문자(HWP 기호 글꼴의 글머리표·가운뎃점이 U+F0A7·U+F09E 등으로 나옴)
_STRIP = re.compile(r"[\s「」『』“”‘’\"'〈〉《》·•∙・ㆍᆞ\ue000-\uf8ff]")
_ELLIPSIS = re.compile(r"…|\.{3,}")
SNAP_MIN_RATIO = 0.85  # 이 이상 비슷하면 LLM이 몇 글자 바꿔 옮긴 것으로 보고 원문 문장으로 바꾼다


def normalize(text: str) -> str:
    return _STRIP.sub("", unicodedata.normalize("NFKC", text))


def _window(doc: ParsedDocument, page: int) -> str | None:
    """해당 쪽 ±1쪽 텍스트 (쪽 경계에 걸친 문장 대응). 해당 쪽이 없으면 None."""
    if doc.page_text(page) is None:
        return None
    return "".join(t for p in (page - 1, page, page + 1) if (t := doc.page_text(p)))


def check_quote(
    docs: list[ParsedDocument], file_id: str | None, page: int | None, quote: str | None
) -> bool:
    if not quote or not file_id or page is None:
        return False
    doc = next((d for d in docs if d.file_id == file_id and d.ok), None)
    if doc is None:
        return False
    window = _window(doc, page)
    if window is None:
        return False
    haystack = normalize(window)
    fragments = [normalize(f) for f in _ELLIPSIS.split(quote)]
    fragments = [f for f in fragments if f]
    if not fragments:
        return False
    pos = 0
    for frag in fragments:
        found = haystack.find(frag, pos)
        if found < 0:
            return False
        pos = found + len(frag)
    return True


def _normalized_with_index(text: str) -> tuple[str, list[int]]:
    """normalize()한 문자열과, 각 글자의 원문 위치."""
    out, idx = [], []
    for i, ch in enumerate(text):
        n = _STRIP.sub("", unicodedata.normalize("NFKC", ch))
        out.append(n)
        idx.extend([i] * len(n))
    return "".join(out), idx


def snap_quote(
    docs: list[ParsedDocument], file_id: str | None, page: int | None, quote: str | None
) -> tuple[str, float] | None:
    """인용이 원문과 조금 다르면(조사·단어 몇 개) 해당 쪽에서 가장 비슷한 원문 구간을 찾아 돌려준다.

    (원문 구간, 유사도). 이미 일치하거나, 비슷한 구간이 없거나, '…'로 자른 인용이면 None.
    """
    if not quote or not file_id or page is None or _ELLIPSIS.search(quote):
        return None
    if check_quote(docs, file_id, page, quote):
        return None
    doc = next((d for d in docs if d.file_id == file_id and d.ok), None)
    window = _window(doc, page) if doc else None
    target = normalize(quote)
    if not window or len(target) < 10:
        return None
    hay, idx = _normalized_with_index(window)
    n = len(target)
    best, best_at = 0.0, -1
    for start in range(0, max(1, len(hay) - n + 1)):
        cand = hay[start:start + n]
        sm = SequenceMatcher(None, target, cand, autojunk=False)
        if sm.real_quick_ratio() < SNAP_MIN_RATIO or sm.quick_ratio() < SNAP_MIN_RATIO:
            continue
        r = sm.ratio()
        if r > best:
            best, best_at = r, start
    if best < SNAP_MIN_RATIO:
        return None
    end = min(best_at + n, len(idx)) - 1
    return window[idx[best_at]:idx[end] + 1].strip().lstrip(".,;: "), best
