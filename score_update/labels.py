"""응찰 기록 CSV → 라벨.

양성: LG응찰=Y (잡음 공고 제외). 음성: LG응찰=N이고 대기업응찰 칸에 LG CNS 말고 다른 대기업이 있는 공고.
통신회선류 음성은 빼지 않고 telecom=True로 표시만 한다(백테스트 민감도용). 같은 공고명(재공고·긴급 등 머리말 제거)+수요기관은 한 사업으로 본다.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

NOISE = ("기념품 통합구매 대행", "디지털서비스_엘지씨엔에스_LG CNS지원서비스")
TELECOM = re.compile(r"회선|전용선|통신서비스|인터넷\s*(?:서비스|망|회선)|통신망|정보통신서비스")
LG = re.compile(r"LG\s*CNS|엘지씨엔에스", re.I)
PERIODS = {"2025H1": "응찰기록_2025상반기.csv", "2026H1": "응찰기록_2026상반기.csv"}


def project_key(name: str, org: str) -> str:
    s = re.sub(r"^\s*(?:\[[^\]]*\]|\([^)]*\)|【[^】]*】)\s*", "", name or "")
    s = re.sub(r"\(?\s*(?:재공고|재입찰|긴급|정정|변경|\d+차)\s*\)?", "", s)
    return re.sub(r"\s+", "", s) + "|" + (org or "").strip()


def _other_big(cell: str) -> list[str]:
    return [p.strip() for p in (cell or "").split(",") if p.strip() and not LG.search(p)]


def build_labels(data_dir: str | Path) -> list[dict]:
    out = []
    for period, fname in PERIODS.items():
        with open(Path(data_dir) / fname, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                name = r["공고명"]
                if r["LG응찰"] == "Y":
                    if any(n in name for n in NOISE):
                        continue
                    label = 1
                elif r["LG응찰"] == "N" and _other_big(r["대기업응찰"]):
                    label = 0
                else:
                    continue
                out.append({
                    "period": period, "bid_no": r["공고번호"], "bid_ord": r["차수"], "name": name, "org": r["수요기관"],
                    "opened_at": int(r["개찰일"].replace("-", "")), "label": label,
                    "telecom": bool(label == 0 and TELECOM.search(name)), "big_bidders": r["대기업응찰"],
                    "project": project_key(name, r["수요기관"]),
                    "fields": None,  # fields.fill이 채움
                })
    return out


def save(labels: list[dict], path: str | Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(labels, ensure_ascii=False, indent=1), encoding="utf-8")


def load(path: str | Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
