"""Prepare reviewed R2 inputs and audit R3 ordinals without overwriting existing data.

No API call, database mutation, Git operation, or human-approval fabrication.
"""
import argparse
import copy
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def checked_source(docroot, relative):
    path = (docroot / relative).resolve()
    if not path.is_relative_to(docroot.resolve()) or not path.is_file():
        raise ValueError("원문 파일 없음/경로 오류: " + str(path))
    return path


def catalog_matches(catalog, bid, path):
    # Require this exact attachment name in the notice/order catalog, not a folder alone.
    return [(number, row) for number, row in enumerate(catalog, 2)
            if row.get("공고번호") == bid
            and row.get("차수") == path.parent.name
            and re.search(re.escape(path.name) + r"(?=$|\s*/\s*)", str(row.get("첨부파일", "")))]


def audit_r3(documents, docroot, catalog, catalog_hash):
    revised = copy.deepcopy(documents)
    audits = []
    for doc in revised:
        meta = doc["metadata"]
        old = str(meta.get("bid_ord") or "").strip()
        bid = str(meta.get("bid_no") or "")
        explicit = str(meta.get("evidence_file") or meta.get("source_file") or "").replace("\\", "/")
        reference = explicit or str(meta.get("evidence_location") or "").replace("\\", "/")
        # A known source file takes precedence over free-form location prose.
        order_hints = set(re.findall(r"(?:^|/)(\d{3})/", reference))
        notice_dir = docroot / "공고문서" / bid
        paths = []
        if bid and notice_dir.is_dir():
            for path in notice_dir.glob("*/*"):
                if not path.is_file() or not re.fullmatch(r"\d{3}", path.parent.name):
                    continue
                if order_hints and path.parent.name not in order_hints:
                    continue
                # Boundary prevents .hwp from matching the prefix of .hwpx.
                if re.search(re.escape(path.name) + r"(?=$|[\s/;,])", reference):
                    matches = catalog_matches(catalog, bid, path)
                    if matches:
                        paths.append((path, matches))
        resolved = ""
        basis = ""
        result = "미해결: 파일·차수·공고목록의 유일한 연결 필요"
        if len(paths) == 1:
            path, matches = paths[0]
            resolved = path.parent.name
            if old and old != resolved:
                result = "충돌: 기존 차수와 공고목록 불일치; 수정 안 함"
            else:
                basis = ("공고목록.csv 행 " + ",".join(str(n) for n, _ in matches)
                         + "; 공고번호·차수·첨부파일명 일치; 원문 파일 존재 확인")
                meta["bid_ord"] = resolved
                meta["bid_ord_basis"] = basis
                meta["ordinal_source_file"] = path.relative_to(docroot).as_posix()
                meta["ordinal_source_sha256"] = digest(path)
                meta["ordinal_catalog_sha256"] = catalog_hash
                meta["ordinal_verification_scope"] = "차수-첨부 연결만 확인; 인용문/개별 공개시점 검증 아님"
                result = "차수 보완" if not old else "기존 차수 연결 확인"
        elif len(paths) > 1:
            result = "미해결: 일치하는 원문 여러 개; 수정 안 함"
        audits.append({"id": doc["id"], "bid_no": bid, "old_bid_ord": old,
                       "resolved_bid_ord": resolved, "new_bid_ord": str(meta.get("bid_ord") or ""),
                       "result": result, "reference": reference, "basis": basis})
    return revised, audits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[3])
    args = parser.parse_args()
    repo = args.repo_root.resolve()
    sys.path.insert(0, str(repo))
    data = args.data_root.resolve()
    processed = data / "processed"
    docroot = data / "documents"
    bundle = Path(__file__).resolve().parent / "r2_r3_review_bundle"
    catalog_path = repo / "정답파일_공유/공고목록.csv"
    common_path = repo / "정답파일_공유/공통필드_초안.xlsx"
    catalog = read_csv(catalog_path)
    from openpyxl import load_workbook
    wb = load_workbook(common_path, read_only=True, data_only=True)
    try:
        iterator = iter(wb["공통필드"].values)
        headers = next(iterator)
        common = [dict(zip(headers, row)) for row in iterator if any(v is not None for v in row)]
    finally:
        wb.close()
    reviews = load(bundle / "r2_source_reviews.json")
    existing_checks = load(bundle / "r2_existing_source_checks.json")
    documents = load(processed / "r2_smoke_documents.json")
    expected_existing = {r["bid_no"] for r in existing_checks}
    if {d["metadata"]["bid_no"] for d in documents} != expected_existing or len(documents) != 4:
        raise ValueError("현재 R2 시험 문서가 검토한 4건 구성과 다릅니다. 덮어쓰지 않고 중단합니다.")
    source_checks = []
    for r in reviews + existing_checks:
        path = checked_source(docroot, r["source_file"])
        if digest(path) != r["source_sha256"]:
            raise ValueError("검토한 원문과 현재 파일이 다릅니다: " + str(path))
        matches = catalog_matches(catalog, r["bid_no"], path)
        if not matches:
            raise ValueError("공고목록의 차수·첨부파일 연결 확인 필요: " + str(path))
        source_checks.append({"bid_no": r["bid_no"], "source_file": r["source_file"],
                              "source_sha256": r["source_sha256"], "catalog_rows": [n for n, _ in matches]})
    for r in reviews:
        matches = [x for x in common if x.get("공고번호") == r["bid_no"]
                   and not str(x.get("자료") or "").startswith("기준표 결과")]
        values = {(int(x["posted_at"]), int(x["known_at"]), x["business_group_id"], x["기관"]) for x in matches}
        expected = (r["posted_at"], r["known_at"], r["business_group_id"], r["agency"])
        if values != {expected}:
            raise ValueError("현재 공통필드와 검토 자료 불일치: " + r["bid_no"])
    questions = read_csv(bundle / "r2_eval_queries.csv")
    gold = load(bundle / "r2_eval_gold.json")
    # Gold is used for evaluation coverage only. Its reasons never form search text.
    from rag.common import prepare_leak_metadata, build_predicate
    for r in reviews:
        meta = prepare_leak_metadata(r["posted_at"], r["known_at"], r["business_group_id"])
        for key in ["bid_no", "bid_ord", "title", "agency", "source_file", "source_sha256",
                    "evidence_location", "known_at_basis", "bid_ord_basis", "review_method", "human_review_status"]:
            meta[key] = r[key]
        meta.update(source="R2", content_type="원문 기반 과업 요약", rfp_publication_time_verified=False)
        documents.append({"id": "R2:" + r["bid_no"] + ":" + r["bid_ord"] + ":scope_review",
                          "text": "공고명: " + r["title"] + "\n과업 요약: " + r["summary"], "metadata": meta})
    if len({d["id"] for d in documents}) != len(documents):
        raise ValueError("R2 문서 ID 중복")
    by_query = {g["query_id"]: g for g in gold}
    coverage = []
    for q in questions:
        filters = {"mode": "EVALUATION", "target_posted_at": int(q["target_posted_at"]),
                   "target_business_group_id": q["target_business_group_id"]}
        keep = build_predicate(filters, source="R2")
        eligible = [d for d in documents if keep(d["metadata"])]
        for link in by_query[q["query_id"]]["links"]:
            included = any(d["metadata"]["bid_no"] == link["candidate_bid_no"]
                           and d["metadata"].get("bid_ord") == link["candidate_bid_ord"] for d in eligible)
            coverage.append({"query_id": q["query_id"], "link_id": link["link_id"],
                             "eligible_count": len(eligible), "gold_in_eligible_pool": included})
            if not included:
                raise ValueError("R2 정답 후보가 필터 적용 후 검색 대상에 없습니다: " + link["link_id"])
    r3_path = processed / "r3_documents_reviewed.json"
    r3_original = load(r3_path)
    r3_revised, audits = audit_r3(r3_original, docroot, catalog, digest(catalog_path))
    # Never change text, dates, groups, existing references or original files.
    for original, updated in zip(r3_original, r3_revised):
        assert original["id"] == updated["id"] and original["text"] == updated["text"]
        for key in ("posted_at", "known_at", "business_group_id"):
            assert original["metadata"].get(key) == updated["metadata"].get(key)
    out = processed / ("r2_r3_inputs_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    out.mkdir()
    write_csv(out / "r2_eval_queries.csv", questions)
    dump(out / "r2_eval_gold.json", gold)
    dump(out / "r2_documents.json", documents)
    dump(out / "r2_candidate_coverage.json", coverage)
    dump(out / "r2_source_checks.json", source_checks)
    dump(out / "r3_documents_with_ordinals.json", r3_revised)
    write_csv(out / "r3_ordinal_audit.csv", audits)
    counts = dict(Counter(row["result"] for row in audits))
    summary = {"r2_questions": len(questions), "r2_links": sum(len(g["links"]) for g in gold),
               "r2_documents": len(documents), "r2_gold_filter_pass": sum(c["gold_in_eligible_pool"] for c in coverage),
               "r2_eligible_counts": {c["query_id"]: c["eligible_count"] for c in coverage},
               "r3_documents": len(r3_revised), "r3_ordinal_results": counts,
               "r3_missing_after": sum(not d["metadata"].get("bid_ord") for d in r3_revised),
               "r3_input_sha256": digest(r3_path), "catalog_sha256": digest(catalog_path),
               "common_sha256": digest(common_path), "r2_base_sha256": digest(processed / "r2_smoke_documents.json"),
               "limitations": [f"R2는 {len(documents)}건의 소규모 개발 평가용 검색 자료",
                               "자료 구성에 평가 대상/알려진 정답을 사용했으므로 전체 공고 성능·독립 시험 성능으로 일반화 불가",
                               "원문 요약·질문은 ChatGPT 작성/대조이며 새 사람 승인 아님",
                               "차수 연결 확인은 원문 인용 전체·개별 문서 공개시점 검증을 대신하지 않음"]}
    dump(out / "preparation_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("저장:", out)
    print("기존 파일/색인 변경 없음. API 호출 및 GitHub 업로드 없음.")


if __name__ == "__main__":
    main()
