"""제안요청정보(rfp_info) 수집 연결 (R1 7-1, 2026-11-30). 브라우저·네트워크 없이 가짜 fetcher로 시험한다."""

import logging
from pathlib import Path

import pytest

from app.schemas import FilterResult
from app.services import document_reader
from app.services import rfp_info as RI
from app.services.agent_bridge import build_analyze_request
from app.services.fetch_rfp import RESULT_COLUMNS
from tests.app.test_agent_bridge import prepared

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504


class FakeFetcher:
    """RfpFetcher와 같은 모양(out_dir, with, fetch). plan[공고번호] = [(상태, 파일명, 등록일시)]"""
    calls: list = []

    def __init__(self, out_dir, plan):
        self.out_dir, self.plan = Path(out_dir), plan

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def fetch(self, bid_no, posted_at=None):
        FakeFetcher.calls.append((bid_no, posted_at))
        rows = []
        for status, name, registered in self.plan.get(bid_no, [("못 받음", "", "")]):
            row = {c: "" for c in RESULT_COLUMNS}
            row.update({"공고번호": bid_no, "차수": "000", "파일명": name, "상태": status, "나라장터 등록일시": registered})
            if status != "못 받음":
                path = self.out_dir / bid_no / "000" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(OLE)
                row["저장 위치"] = str(path).replace("\\", "/")
            else:
                row["사유"] = "제안요청정보에 파일 없음"
            rows.append(row)
        return rows


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("RFP_INFO_DIR", str(tmp_path / "rfp_info"))
    monkeypatch.setenv("INCLUDE_RFP_INFO", "1")
    FakeFetcher.calls = []
    return tmp_path / "rfp_info"


def no_rfp(bid, **kw):
    """첨부에 제안요청서가 없는 공고 (규칙 필터 통과)"""
    return prepared(bid_no=bid, file_2_name=None, file_2_url=None, **kw)


def run_collect(notices, plan, **kw):
    return RI.collect(notices, fetcher_factory=lambda out_dir: FakeFetcher(out_dir, plan), **kw)


PLAN = {
    "B1": [("받음", "제안요청서.hwp", "2026-10-01 10:00:00"), ("받음", "제안요청서(별첨).hwp", "2026-10-02 18:00:00"),
           ("받음", "제안요청서(수정).hwp", "2026-10-03 09:00:00")],
    "B2": [("받음(대체)", "과업지시서.hwp", "2026-10-01 10:00:00")],
    "B3": [("못 받음", "", "")],
}


# ---------------------------------------------------------------- 수집

def test_collects_only_filter_passed_notices_without_rfp(store):
    has_rfp = prepared(bid_no="B4")  # 첨부 2에 제안요청서.pdf
    excluded = no_rfp("B5")
    excluded = excluded.model_copy(update={"filter": FilterResult(decision="excluded")})
    res = run_collect([no_rfp("B1"), no_rfp("B3"), has_rfp, excluded], PLAN)
    assert res == {"fetched": ["B1", "B3"], "skipped": []}
    assert FakeFetcher.calls == [("B1", "20261002"), ("B3", "20261002")]  # 000차수면 그 게시일
    assert (store / "B1" / RI.RESULT_FILE).exists() and (store / "B1" / "000" / "제안요청서.hwp").exists()


def test_later_order_passes_no_posted_at_and_existing_results_are_skipped(store):
    run_collect([no_rfp("B1", bid_order="001")], PLAN)
    assert FakeFetcher.calls == [("B1", None)]
    assert run_collect([no_rfp("B1")], PLAN) == {"fetched": [], "skipped": ["B1"]}  # 결과 표가 있으면 다시 받지 않음


def test_retry_failed_refetches_only_notices_without_received_files(store):
    run_collect([no_rfp("B1"), no_rfp("B3")], PLAN)
    FakeFetcher.calls = []
    assert run_collect([no_rfp("B1"), no_rfp("B3")], PLAN, retry_failed=True) == {"fetched": ["B3"], "skipped": ["B1"]}


def test_setting_off_means_no_collection_and_no_inclusion(store, monkeypatch):
    run_collect([no_rfp("B1")], PLAN)
    monkeypatch.setenv("INCLUDE_RFP_INFO", "0")
    FakeFetcher.calls = []
    assert run_collect([no_rfp("B9")], PLAN) == {"fetched": [], "skipped": []} and FakeFetcher.calls == []
    assert RI.load_rfp_info("B1", "OPERATION", "2026-10-02 09:00:00") == []
    req = build_analyze_request(no_rfp("B1"), request_id="r1", rfp_info=[{"name": "x.hwp", "url": "file:///x.hwp"}])
    assert all(not a.file_id.startswith("rfp_info") for a in req.attachments)


# ---------------------------------------------------------------- 분석 때 읽기

def test_received_and_substitute_rows_only_with_fixed_file_ids(store):
    run_collect([no_rfp("B1"), no_rfp("B2"), no_rfp("B3")], PLAN)
    b1 = RI.load_rfp_info("B1", "OPERATION", "2026-10-02 09:00:00")
    assert [(x["file_id"], x["name"], x["status"]) for x in b1] == [
        ("rfp_info", "제안요청서.hwp", "받음"), ("rfp_info_2", "제안요청서(별첨).hwp", "받음"),
        ("rfp_info_3", "제안요청서(수정).hwp", "받음")]
    assert all(x["url"].startswith("file:///") for x in b1)
    assert [x["status"] for x in RI.load_rfp_info("B2", "OPERATION", "2026-10-02")] == ["받음(대체)"]
    assert RI.load_rfp_info("B3", "OPERATION", "2026-10-02") == []  # 못 받음은 넣지 않음


def test_evaluation_mode_drops_files_registered_after_posting_date(store, caplog):
    run_collect([no_rfp("B1")], PLAN)
    with caplog.at_level(logging.INFO, logger="app.services.rfp_info"):
        got = RI.load_rfp_info("B1", "EVALUATION", "2026-10-02 09:00:00")
    # 전날(10-01)·당일(10-02, 게시 시각보다 늦어도 날짜 기준)은 포함, 다음날(10-03)은 제외. file_id는 그대로
    assert [(x["file_id"], x["name"]) for x in got] == [("rfp_info", "제안요청서.hwp"), ("rfp_info_2", "제안요청서(별첨).hwp")]
    assert "B1" in caplog.text and "제안요청서(수정).hwp" in caplog.text and "20261003" in caplog.text and "20261002" in caplog.text


def test_operation_mode_keeps_files_registered_after_posting_date(store):
    run_collect([no_rfp("B1")], PLAN)
    assert len(RI.load_rfp_info("B1", "OPERATION", "2026-10-02 09:00:00")) == 3


def test_build_request_adds_rfp_info_attachments(store):
    run_collect([no_rfp("B1")], PLAN)
    p = no_rfp("B1")
    req = build_analyze_request(p, request_id="r1", rfp_info=RI.load_rfp_info("B1", "OPERATION", p.notice.notice_date))
    ids = [a.file_id for a in req.attachments]
    assert ids[-3:] == ["rfp_info", "rfp_info_2", "rfp_info_3"]
    assert req.attachments[-1].url.startswith("file:///")


# ---------------------------------------------------------------- prev_rfp

def test_previous_rfp_is_skipped_only_when_a_received_rfp_info_is_included(store):
    run_collect([no_rfp("B1"), no_rfp("B2"), no_rfp("B3")], PLAN)
    n = no_rfp("B1").notice
    assert RI.needs_previous_rfp(n, RI.load_rfp_info("B1", "OPERATION", "2026-10-02")) is False   # 받음 → prev_rfp 안 가져옴
    assert RI.needs_previous_rfp(n, RI.load_rfp_info("B2", "OPERATION", "2026-10-02")) is True    # 받음(대체)만 → 원본대로
    assert RI.needs_previous_rfp(n, []) is True                                                  # 없음 → 원본대로
    assert RI.needs_previous_rfp(prepared(bid_no="B4").notice, []) is False                       # 첨부에 RFP 있음 → 원래도 안 찾음


def test_previous_rfp_is_needed_when_received_files_are_all_excluded_in_evaluation(store):
    run_collect([no_rfp("B6")], {"B6": [("받음", "제안요청서.hwp", "2026-12-01 10:00:00")]})
    assert RI.needs_previous_rfp(no_rfp("B6").notice, RI.load_rfp_info("B6", "EVALUATION", "2026-10-02")) is True


# ---------------------------------------------------------------- file:// 읽기

def test_file_url_is_read_locally_and_original_is_kept(tmp_path, monkeypatch):
    src = tmp_path / "한글 폴더" / "제안요청서.hwpx"  # 확장자는 hwpx, 내용은 hwp(OLE) → 첫 바이트로 hwp
    src.parent.mkdir()
    src.write_bytes(OLE)
    seen = []
    monkeypatch.setattr(document_reader, "read_hwp", lambda path: seen.append(path) or "1. 입찰참가자격\n본문")

    def no_network(*a, **k):
        raise AssertionError("file://은 내려받지 않는다")
    monkeypatch.setattr(document_reader.requests, "get", no_network)
    r = document_reader.read_document_structured(src.as_uri(), "제안요청서.hwpx")
    assert r["success"] is True and r["format"] == "hwp" and seen and seen[0].suffix == ".hwp"
    assert seen[0] != src and not seen[0].exists()  # 임시 사본으로 읽고 지움
    assert src.exists() and src.read_bytes() == OLE  # 읽은 뒤에도 원본이 남아 있음
