"""나라장터 공고 상세의 '제안요청정보' 칸에서 제안요청서를 자동으로 받는다.

왜 필요한가
    나라장터는 제안요청서를 첨부파일이 아니라 공고 상세 화면의 '제안요청정보' 칸에만
    올리는 경우가 많고, 이 칸은 공개 API에 없다. 123건 중 62건이 이런 경우였다.
    이 스크립트는 사람이 사이트에서 하던 일(공고번호 검색 → 상세 열기 → 제안요청정보
    칸에서 파일 받기)을 Playwright로 대신한다. 저장 창은 뜨지 않는다.

사용법
    pip install playwright
    playwright install chromium          # 처음 한 번
    (윈도우에서 python이 'not found'면 python 대신 py:  py -m pip install playwright
     / py -m playwright install chromium / py fetch_rfp.py ...)

    # 공고번호를 직접 주기
    python fetch_rfp.py R26BK01407824 R26BK01453533 --out 공고문서

    # 공고목록.csv의 공고를 전부 (000차수 기준), 제안요청서가 아직 없는 공고만
    python fetch_rfp.py --csv 공고목록.csv --only-missing --out 공고문서

    # 코드에서 부르기 (R1 문서 준비 단계 등)
    from fetch_rfp import RfpFetcher
    with RfpFetcher(out_dir="공고문서") as f:
        rows = f.fetch("R26BK01407824", posted_at="20260323")

결과
    - 파일: {out}/{공고번호}/{차수}/{원본 파일명}
    - 표:   --log 경로(기본 fetch_rfp_result.csv)에 한 행 = 받은 파일 1개 또는 실패 1건.
            열은 정답파일 '제안요청서_추가수집.csv'와 같게 맞췄고 '상태', '사유'를 더했다.
    - fetch()는 같은 내용을 dict 목록으로 돌려준다. 실패해도 예외를 던지지 않고
      상태='못 받음' + 사유를 담은 행을 돌려준다.

지켜야 할 것
    - 요청 사이 최소 1초 쉰다(--delay, 기본 1.5초). 대량 수집 금지: 필요한 공고만.
    - API 키는 쓰지 않는다(사이트 화면 조작). 로그인도 필요 없다.
    - 나라장터 화면 구조(요소 id, 화면 함수 이름)가 바뀌면 SELECTORS / JS 부분만 고치면 된다.
"""
from __future__ import annotations

import argparse
import csv
import html
import os
import re
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

START_URL = os.environ.get("FETCH_RFP_START_URL", "https://www.g2b.go.kr/")  # 시험용으로만 바꿈

# 나라장터 화면의 요소 id. 2026-11 기준으로 확인한 값이다.
SELECTORS = {
    "main_bizno": '[id$="_totBizNo"]',             # 첫 화면 통합검색의 공고번호 칸
    "main_search": '[id$="_btnUntyDtlSrch"]',      # 첫 화면 통합검색 버튼
    "result_bizno": "mf_wfm_container_sbxBizNo",   # 검색 결과 화면의 공고번호 칸
    "result_search": "mf_wfm_container_btnS0001",  # 검색 결과 화면의 검색 버튼
    "result_grid": "mf_wfm_container_grdTotalSrch",
    "result_first": "mf_wfm_container_grdTotalSrch_0_untyTitleTd",
    "detail_close": "FIUA027_01_close",            # 공고 상세 팝업 닫기
    "rfp_grid_suffix": "_grdPrpsDmndInfoView",     # 상세 안의 제안요청정보 표
}

RESULT_COLUMNS = [
    "공고번호", "차수", "파일명", "크기(바이트)", "나라장터 저장명", "출처", "저장 위치", "비고",
    "제안요청번호", "제안요청차수", "나라장터 등록일시", "000차수 게시일", "게시일 대비", "시점 판단",
    "상태", "사유",
]
SOURCE = "나라장터 공고 상세 > 제안요청정보 (API 첨부파일 아님)"


# ---------------------------------------------------------------- 작은 도우미

def safe_name(name: str) -> str:
    """윈도우에서 못 쓰는 글자만 바꾼다. 원본 이름을 최대한 유지한다.
    나라장터 표는 괄호 등을 &#40; &#41; 같은 HTML 표기로 주므로 먼저 원래 글자로 되돌린다(11/25 실사이트 확인)."""
    name = html.unescape(html.unescape(name or ""))
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name).strip().rstrip(".")
    return name or "제안요청서"


def compare_to_posted(registered: str, posted_at: str | None) -> tuple[str, str]:
    """나라장터 등록일시와 000차수 게시일을 비교해 (게시일 대비, 시점 판단)을 만든다.

    registered: '2026-03-24 15:10:21' 형식, posted_at: '20260323' 또는 '2026-03-23...'
    """
    if not registered or not posted_at:
        return "", "게시일 또는 등록일시가 없어 판단 못 함"
    reg = re.sub(r"\D", "", registered)[:8]
    pos = re.sub(r"\D", "", str(posted_at))[:8]
    if len(reg) < 8 or len(pos) < 8:
        return "", "날짜 형식을 읽지 못함"
    if reg < pos:
        return "이전", "000 게시 시점에 공개돼 있던 자료"
    if reg == pos:
        return "당일", "000 게시 시점에 공개돼 있던 자료"
    return "이후", "000 게시 이후 등록. 변경공고 시점 자료로 취급"


# 파일 앞부분 몇 바이트로 실제 형식을 본다(확장자만 바꾼 다른 파일·오류 페이지 저장을 잡기 위해).
SIGNATURES = {
    # 한글은 이름이 .hwp인데 속은 hwpx(zip)이거나 그 반대인 진짜 파일이 있다
    # (정답 데이터에서 확인: R26BK01547046 제안요청서.hwpx, R26BK01463951 과업지시서.hwp).
    # 그래서 hwp·hwpx는 두 형식 모두 정상으로 본다.
    ".hwp": [b"\xd0\xcf\x11\xe0", b"PK\x03\x04"],
    ".hwpx": [b"PK\x03\x04", b"\xd0\xcf\x11\xe0"],
    ".pdf": [b"%PDF"],
    ".zip": [b"PK\x03\x04"],
    ".docx": [b"PK\x03\x04"], ".xlsx": [b"PK\x03\x04"], ".pptx": [b"PK\x03\x04"],
    ".doc": [b"\xd0\xcf\x11\xe0"], ".xls": [b"\xd0\xcf\x11\xe0"], ".ppt": [b"\xd0\xcf\x11\xe0"],
}


def check_file(path: Path, orig_name: str, server_name: str) -> str:
    """받은 파일 자체로 할 수 있는 확인. 문제가 없으면 '', 있으면 사유.

    - 크기 0
    - 원본 이름과 나라장터 저장명의 확장자가 다름 (다른 행의 파일을 받았을 가능성)
    - 파일 앞부분이 확장자와 맞지 않음 (예: .hwp인데 내용은 PDF나 오류 웹페이지)
    알 수 없는 확장자는 형식 확인을 건너뛴다.
    """
    size = path.stat().st_size
    if size == 0:
        return "받은 파일 크기 0"
    ext = Path(orig_name).suffix.lower()
    sext = Path(server_name or "").suffix.lower()
    if sext and ext and sext != ext:
        return f"확장자 다름(원본 {ext}, 나라장터 저장명 {sext})"
    sigs = SIGNATURES.get(ext)
    if sigs:
        with open(path, "rb") as f:
            head = f.read(8)
        if not any(head.startswith(sg) for sg in sigs):
            return f"파일 형식이 {ext}가 아님(앞부분 {head[:4]!r})"
    return ""


def is_rfp_row(r: dict) -> bool:
    """제안요청정보 표의 한 행이 제안요청서인지(문서명 또는 파일명에 '제안요청서')."""
    text = html.unescape(r.get("docNm") or "") + " " + html.unescape(r.get("orgnlAtchFileNm") or "")
    return "제안요청서" in text


def fail_row(bid_no: str, ord_: str, reason: str, posted_at: str | None = None) -> dict:
    row = {c: "" for c in RESULT_COLUMNS}
    row.update({"공고번호": bid_no, "차수": ord_, "출처": SOURCE,
                "000차수 게시일": re.sub(r"\D", "", str(posted_at or ""))[:8],
                "상태": "못 받음", "사유": reason})
    return row


# ---------------------------------------------------------------- 화면 조작 JS

JS_OPEN_RESULT_SEARCH = """([bizSel, btnSel, bizNo]) => {
  const inp = document.querySelector(bizSel), btn = document.querySelector(btnSel);
  if (!inp || !btn) return 'no-main';
  const comp = $p.getComponentById(inp.id);
  if (comp && comp.setValue) comp.setValue(bizNo); else inp.value = bizNo;
  btn.click(); return 'ok';
}"""

JS_SEARCH_ON_RESULT = """([closeId, bizId, btnId, bizNo]) => {
  const c = document.getElementById(closeId); if (c) c.click();
  const comp = $p.getComponentById(bizId); const btn = document.getElementById(btnId);
  if (!comp || !btn) return 'no-result-page';
  comp.setValue(bizNo); btn.click(); return 'ok';
}"""

# 검색 결과 표는 일반 그리드가 아니라 generator라서 데이터 대신 화면 칸(첫 행의 공고번호 칸)을 읽는다.
# 2026-11-25 실제 사이트에서 확인: 첫 행 id = {gridId}_0_bizNo, 글자 = 공고번호.
JS_FIRST_ROW_IS = """([gridId, bizNo]) => {
  const b = document.getElementById(gridId + '_0_bizNo');
  return !!b && b.innerText.trim() === bizNo;
}"""

JS_OPEN_DETAIL = """([firstId, gridId]) => {
  const td = document.getElementById(firstId);
  if (!td) return '';
  const s = $p.getComponentById(gridId).getScope().scope;
  s.scwin.fiSrchcom.moveUntyDtlFromBizNm(0);
  return td.title || 'opened';
}"""

JS_READ_RFP_GRID = """(suffix) => {
  const el = document.querySelector('[id$="' + suffix + '"]');
  if (!el) return null;
  const g = $p.getComponentById(el.id);
  return g.getAllJSON().map((r, i) => Object.assign({__idx: i}, r));
}"""

# 나라장터의 다운로드 함수는 dlPrpsDmndInfoL(표의 데이터 목록)의 idx번째 행에서 첨부번호를 꺼내 받는다
# (2026-11-25 화면 코드 확인). 그래서 누르기 직전에 그 행의 첨부번호·파일순번이 우리가 받으려는 행과
# 같은지 확인하고, 다르면 누르지 않는다. 정답 파일 없이도 '엉뚱한 파일'을 막는 장치.
_JS_ROW_CHECK = """
  const el = document.querySelector('[id$="' + suffix + '"]');
  const sc = $p.getComponentById(el.id).getScope().scope;
  const dl = sc.dlPrpsDmndInfoL;
  if (!dl) return 'no-datalist';
  const rj = dl.getRowJSON(idx) || {};
  if (rj.rfpUntyAtchFileNo !== untyNo || String(rj.rfpAtchFileSqno) !== String(sqno)) return 'mismatch';
"""
JS_ROW_MATCHES = "([suffix, idx, untyNo, sqno]) => {" + _JS_ROW_CHECK + "  return 'ok';\n}"
JS_CLICK_FILE = ("([suffix, idx, untyNo, sqno]) => {" + _JS_ROW_CHECK +
                 "  sc.scwin.fnGrdView_oncellclick(idx, 2, 'orgnlAtchFileNm');\n  return 'ok';\n}")

# 첫 화면 공지 팝업(나라장터 공지사항, 2026-11-25 기준 5개)은 저절로 닫히지 않으므로 각 창의 닫기(X)를 누른다.
# '오늘 하루 보지 않기'는 누르지 않는다(매번 새 브라우저라 의미 없음). 닫은 개수를 돌려준다.
JS_CLOSE_NOTICES = """() => {
  const btns = [...document.querySelectorAll('.w2window[id*="_poup"] .w2window_close')]
    .filter(b => b.closest('.w2window').offsetParent !== null);
  btns.forEach(b => b.click());
  return btns.length;
}"""

JS_CLOSE_DETAIL = """(closeId) => { const b = document.getElementById(closeId); if (b) b.click(); return 'closed'; }"""


# ---------------------------------------------------------------- 본체

@dataclass
class Options:
    out_dir: Path = Path("공고문서")
    delay: float = 1.5            # 요청 사이 쉬는 시간(초). 1초 미만으로 줄이지 말 것
    grid_timeout: float = 20.0    # 제안요청정보 표가 뜨기까지 기다리는 최대 시간(초)
    download_timeout: float = 90.0
    headed: bool = False          # True면 브라우저 창을 띄움(문제 볼 때)
    all_docs: bool = False        # True면 처음부터 제안요청정보의 문서를 전부 받음
                                  # (False여도 제안요청서가 하나도 없으면 다른 문서를 자동으로 받고 '받음(대체)'로 표시)
    ord_dir: str = "000"          # 저장 폴더의 차수 이름(정답 데이터는 000으로 통일)


class RfpFetcher:
    def __init__(self, out_dir="공고문서", **kw):
        self.opt = Options(out_dir=Path(out_dir), **kw)
        if self.opt.delay < 1.0:
            raise ValueError("delay는 1초 이상이어야 합니다 (나라장터 부담 방지).")
        self._pw = self._browser = self._ctx = self.page = None
        self._on_result_page = False

    # -- 브라우저 열고 닫기
    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=not self.opt.headed)
        # accept_downloads=True: 다운로드를 Playwright가 받아서 저장 창이 뜨지 않는다.
        self._ctx = self._browser.new_context(accept_downloads=True, locale="ko-KR")
        self.page = self._ctx.new_page()
        try:
            self._open_start()
        except Exception:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc):
        for obj in (self._ctx, self._browser):
            try:
                obj and obj.close()
            except Exception:
                pass
        if self._pw:
            self._pw.stop()

    # -- 한 공고
    def fetch(self, bid_no: str, posted_at: str | None = None) -> list[dict]:
        """공고 1건의 제안요청서를 받는다. 실패해도 예외 대신 '못 받음' 행을 돌려준다."""
        bid_no = bid_no.strip()
        try:
            # 화면이 덜 준비된 상태 등으로 가끔 한 번 실패한다(11/25 실사이트: 첫 검색이 결과 화면으로
            # 안 넘어감). 그때는 첫 화면부터 다시 열고 한 번만 더 시도한다.
            for attempt in (1, 2):
                try:
                    return self._fetch(bid_no, posted_at)
                except Exception as e:  # 화면 구조 변경, 네트워크 오류 등
                    self._close_detail()
                    self._recover()
                    if attempt == 2:
                        msg = str(e).splitlines()[0] if str(e) else ""
                        return [fail_row(bid_no, self.opt.ord_dir,
                                         f"오류(2번 시도): {type(e).__name__}: {msg}"[:300], posted_at)]
                    time.sleep(self.opt.delay)
        finally:
            self._close_detail()
            time.sleep(self.opt.delay)

    def _fetch(self, bid_no, posted_at):
        p, S = self.page, SELECTORS
        # 1) 공고번호 검색 (첫 화면 → 검색 결과 화면, 이후로는 결과 화면에서 바로)
        # 결과 화면 칸이 이미 있으면 결과 화면에서 검색(앞 공고가 중간에 실패해도 상태가 꼬이지 않게 매번 화면으로 판단)
        self._on_result_page = p.query_selector("#" + S["result_bizno"]) is not None
        if not self._on_result_page:
            r = p.evaluate(JS_OPEN_RESULT_SEARCH, [S["main_bizno"], S["main_search"], bid_no])
            if r != "ok":
                return [fail_row(bid_no, self.opt.ord_dir, "첫 화면 검색칸을 찾지 못함(화면 구조 변경 확인)", posted_at)]
            p.wait_for_selector("#" + S["result_bizno"], state="attached", timeout=30_000)
            self._on_result_page = True
        else:
            r = p.evaluate(JS_SEARCH_ON_RESULT, [S["detail_close"], S["result_bizno"], S["result_search"], bid_no])
            if r != "ok":
                return [fail_row(bid_no, self.opt.ord_dir, "검색 결과 화면을 찾지 못함", posted_at)]
        # 결과 표 첫 행이 '이 공고번호'로 바뀔 때까지 기다림.
        # (앞 공고의 결과가 남아 있는 상태에서 상세를 열면 엉뚱한 공고를 받게 되므로 꼭 확인)
        # 공고번호가 정확히 같을 때만 진행하므로 엉뚱한 공고를 받을 일은 없다.
        try:
            p.wait_for_function(JS_FIRST_ROW_IS, arg=[S["result_grid"], bid_no], timeout=15_000)
        except Exception:
            return [fail_row(bid_no, self.opt.ord_dir, "검색 결과 없음", posted_at)]

        # 2) 공고 상세 열기. 앞 공고의 상세(제안요청정보 표)가 남아 있으면 그 파일을 받게 되므로 사라졌는지 먼저 확인
        try:
            p.wait_for_selector('[id$="%s"]' % S["rfp_grid_suffix"], state="detached", timeout=10_000)
        except Exception:
            return [fail_row(bid_no, self.opt.ord_dir, "앞 공고 상세 창이 닫히지 않음(다시 실행 필요)", posted_at)]
        title = p.evaluate(JS_OPEN_DETAIL, [S["result_first"], S["result_grid"]])
        if not title:
            return [fail_row(bid_no, self.opt.ord_dir, "검색 결과 없음", posted_at)]

        # 3) 제안요청정보 표 읽기 (표가 늦게 뜨므로 기다림. 없으면 '제안요청정보 없음')
        rows = None
        deadline = time.time() + self.opt.grid_timeout
        while time.time() < deadline:
            rows = p.evaluate(JS_READ_RFP_GRID, S["rfp_grid_suffix"])
            if rows:
                break
            time.sleep(1.0)
        if rows is None:
            return [fail_row(bid_no, self.opt.ord_dir, "제안요청정보 칸 없음(수의시담·자체공고 등)", posted_at)]
        all_files = [r for r in rows if r.get("rfpRowType") == "doc" and r.get("rfpUntyAtchFileNo")]
        if not all_files:
            return [fail_row(bid_no, self.opt.ord_dir, "제안요청정보에 파일 없음", posted_at)]
        # 고르는 순서
        #  1) 문서명이나 파일명에 '제안요청서'가 있는 파일 (문서명은 기타문서인데 파일명이 제안요청서인 경우 포함)
        #  2) 하나도 없으면(과업지시서만 올린 공고 등) 제안요청정보의 다른 문서를 전부 받고
        #     상태를 '받음(대체)'로 남긴다 → 제안요청서가 아닐 수 있으니 사람이 확인
        #  --all-docs면 처음부터 전부 받는다(상태는 '받음')
        fallback = ""
        if self.opt.all_docs:
            docs = all_files
        else:
            docs = [r for r in all_files if is_rfp_row(r)]
            if not docs:
                docs = all_files
                kinds = ", ".join(sorted({html.unescape(r.get("docNm") or "이름없음") for r in all_files}))
                fallback = f"제안요청서로 표시된 파일이 없어 다른 문서를 대신 받음({kinds}) - 확인 필요"

        # 4) 파일 받기. 같은 파일(통합첨부번호+파일순번)이 여러 행에 있으면 한 번만.
        out, seen, used = [], set(), set()
        folder = self.opt.out_dir / bid_no / self.opt.ord_dir
        folder.mkdir(parents=True, exist_ok=True)
        for r in docs:
            key = (r.get("rfpUntyAtchFileNo"), str(r.get("rfpAtchFileSqno")), r.get("orgnlAtchFileNm"))
            if key in seen:
                continue
            seen.add(key)
            if out:  # 한 공고에서 파일을 여러 개 받을 때도 사이사이 쉰다
                time.sleep(self.opt.delay)
            row = self._download_row(bid_no, r, folder, posted_at, used)
            if fallback and row["상태"] == "받음":
                row["상태"] = "받음(대체)"
                row["비고"] = " / ".join(x for x in (row["비고"], fallback) if x)
            out.append(row)
        return out

    def _download_row(self, bid_no, r, folder, posted_at, used):
        orig = safe_name(r.get("orgnlAtchFileNm") or "제안요청서")
        # 이름은 같은데 다른 파일이 한 공고에 둘 이상이면 덮어쓰지 않도록 _2, _3을 붙인다
        stem, ext, n = Path(orig).stem, Path(orig).suffix, 2
        while orig in used:
            orig = f"{stem}_{n}{ext}"; n += 1
        used.add(orig)
        registered = r.get("inptDt") or ""
        diff, judge = compare_to_posted(registered, posted_at)
        row = fail_row(bid_no, self.opt.ord_dir, "", posted_at)
        row.update({"파일명": orig, "제안요청번호": r.get("rfpNo", ""), "제안요청차수": r.get("rfpOrd", ""),
                    "나라장터 등록일시": registered, "게시일 대비": diff, "시점 판단": judge,
                    "비고": html.unescape(r.get("docNm") or "")})
        target = folder / orig
        try:
            args = [SELECTORS["rfp_grid_suffix"], r["__idx"], r.get("rfpUntyAtchFileNo"), r.get("rfpAtchFileSqno", 1)]
            check = self.page.evaluate(JS_ROW_MATCHES, args)
            if check != "ok":
                row["사유"] = ("표의 행과 받을 파일이 맞지 않아 받지 않음" if check == "mismatch"
                              else "제안요청정보 데이터 목록을 찾지 못함(화면 구조 변경 확인)")
                return row
            with self.page.expect_download(timeout=self.opt.download_timeout * 1000) as info:
                self.page.evaluate(JS_CLICK_FILE, args)
            dl = info.value
            if dl.failure():
                row["사유"] = f"다운로드 실패: {dl.failure()}"
                return row
            dl.save_as(target)  # 다운로드가 끝날 때까지 기다린 뒤 저장
        except Exception as e:
            row["사유"] = ("다운로드 시간 초과" if "Timeout" in type(e).__name__ else f"다운로드 오류: {e}")[:300]
            return row
        size = target.stat().st_size
        row.update({"크기(바이트)": size, "나라장터 저장명": dl.suggested_filename})
        problem = check_file(target, orig, dl.suggested_filename)
        if problem:
            row["사유"] = problem  # 파일은 남겨 두되 '못 받음'으로 표시 → 사람이 확인
            row["저장 위치"] = str(target).replace("\\", "/")
            return row
        row.update({
                    "저장 위치": str(target).replace("\\", "/"), "상태": "받음", "사유": ""})
        return row

    def _open_start(self):
        self.page.goto(START_URL, wait_until="domcontentloaded", timeout=60_000)
        # $p는 화면이 비어 있을 때도 먼저 생기므로, 검색칸이 실제로 뜰 때까지 기다린다(실사이트 확인).
        self.page.wait_for_selector(SELECTORS["main_bizno"], state="attached", timeout=60_000)
        # 검색칸이 생긴 뒤에도 공지 팝업 등을 불러오는 중이면 검색 버튼이 먹지 않을 수 있어 잠시 더 기다린다
        try:
            self.page.wait_for_load_state("networkidle", timeout=15_000)
        except Exception:
            pass
        # 공지 팝업은 조금씩 늦게 뜨므로 몇 번 나눠서 닫는다(실사이트에서 닫은 뒤 검색 정상 확인)
        for _ in range(3):
            time.sleep(1.0)
            try:
                self.page.evaluate(JS_CLOSE_NOTICES)
            except Exception:
                pass

    def _recover(self):
        try:
            self._open_start()
        except Exception:
            pass  # 다음 공고에서 다시 오류가 나면 그 행에 사유가 남는다

    def _close_detail(self):
        try:
            self.page and self.page.evaluate(JS_CLOSE_DETAIL, SELECTORS["detail_close"])
        except Exception:
            pass


# ---------------------------------------------------------------- 명령줄

def targets_from_csv(path: Path, only_missing: bool) -> list[tuple[str, str]]:
    """공고목록.csv에서 (공고번호, 000차수 게시일) 목록. only_missing이면 제안요청서 없는 공고만."""
    out, seen = [], set()
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r.get("차수", "000") != "000" or r["공고번호"] in seen:
                continue
            if only_missing and (r.get("제안요청서 있음", "").strip() in ("예", "Y", "y", "1", "True")):
                continue
            seen.add(r["공고번호"])
            out.append((r["공고번호"], re.sub(r"\D", "", r.get("게시일시", ""))[:8]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="나라장터 제안요청정보에서 제안요청서 받기")
    ap.add_argument("bids", nargs="*", help="공고번호 (예: R26BK01407824)")
    ap.add_argument("--csv", type=Path, help="공고목록.csv (공고번호·차수·게시일시 열)")
    ap.add_argument("--only-missing", action="store_true", help="CSV에서 제안요청서가 없는 공고만")
    ap.add_argument("--posted", help="공고번호를 직접 줄 때 000차수 게시일(YYYYMMDD). 시점 판단용")
    ap.add_argument("--out", type=Path, default=Path("공고문서"))
    ap.add_argument("--log", type=Path, default=Path("fetch_rfp_result.csv"))
    ap.add_argument("--delay", type=float, default=1.5)
    ap.add_argument("--headed", action="store_true", help="브라우저 창을 띄워서 실행")
    ap.add_argument("--all-docs", action="store_true",
                    help="제안요청정보의 문서를 처음부터 전부 받기 (없어도 제안요청서가 없으면 자동으로 대체해 받음)")
    a = ap.parse_args(argv)

    targets = [(b, a.posted) for b in a.bids]
    if a.csv:
        targets += targets_from_csv(a.csv, a.only_missing)
    if not targets:
        ap.error("공고번호나 --csv 중 하나는 있어야 합니다.")

    results = []
    # 결과 표는 한 공고 끝날 때마다 바로 써 둔다(중간에 멈춰도 그때까지 결과가 남도록)
    with open(a.log, "w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=RESULT_COLUMNS)
        w.writeheader()
        fp.flush()
        f = RfpFetcher(out_dir=a.out, delay=a.delay, headed=a.headed, all_docs=a.all_docs)
        try:
            f.__enter__()
        except Exception as e:
            print(f"나라장터 첫 화면을 열지 못했습니다: {type(e).__name__}: {str(e)[:200]}")
            print("인터넷 연결 또는 나라장터 점검 여부를 확인한 뒤 다시 실행하세요.")
            return 1

        def stop(*_):
            # Ctrl+C: Playwright가 기다리는 중에 멈추면 정리 단계가 멈춰 버려서(시험에서 확인),
            # 결과 표는 공고마다 이미 저장돼 있으므로 정리 없이 바로 끝낸다. 브라우저도 같이 닫힌다.
            print(f"\n중간에 멈춤(Ctrl+C). 여기까지 결과 {len(results)}행은 {a.log}에 저장됨.", flush=True)
            os._exit(130)
        signal.signal(signal.SIGINT, stop)

        for i, (bid, posted) in enumerate(targets, 1):
            rows = f.fetch(bid, posted_at=posted)
            results += rows
            w.writerows(rows)
            fp.flush()
            for r in rows:
                if r["상태"] == "받음":
                    detail = r["파일명"]
                elif r["상태"] == "받음(대체)":
                    detail = f"{r['파일명']} ({r['비고'].split(' / ')[0]}, 제안요청서 아님 - 확인 필요)"
                else:
                    detail = " / ".join(x for x in (r["파일명"], r["사유"]) if x)
                print(f"[{i}/{len(targets)}] {bid} {r['상태']} {detail}", flush=True)
        f.__exit__()

    ok = sum(r["상태"] == "받음" for r in results)
    sub = sum(r["상태"] == "받음(대체)" for r in results)
    extra = f", 대체로 받음 {sub}개(제안요청서 아닐 수 있음)" if sub else ""
    print(f"끝: 파일 {ok}개 받음{extra}, 못 받음 {len(results) - ok - sub}건 → {a.log}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
