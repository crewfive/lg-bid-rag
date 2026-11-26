import csv
from datetime import datetime
from pathlib import Path


CSV_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "company_industries_lgcns.csv"
)


def load_company_industries() -> list[dict]:
    rows = []

    with open(
        CSV_PATH,
        "r",
        encoding="utf-8-sig",
    ) as f:

        reader = csv.DictReader(
            line
            for line in f
            if not line.startswith("#")
        )

        for row in reader:
            rows.append(row)

    return rows

def get_valid_company_industries(
    notice_date: str,
) -> list[dict]:

    notice_day = datetime.strptime(
        notice_date[:10],
        "%Y-%m-%d",
    ).date()

    valid = []

    for row in load_company_industries():

        registered = datetime.strptime(
            row["최초등록일"],
            "%Y-%m-%d",
        ).date()

        if registered > notice_day:
            continue

        status = row["상태"].strip()

        if status not in {
            "",
            "정상",
            "(빈칸=유효로 봄)",
        }:
            continue

        expiry = row["만료일"].strip()

        if (
            expiry
            and expiry != "(빈칸=무기한)"
        ):
            expiry_day = datetime.strptime(
                expiry,
                "%Y-%m-%d",
            ).date()

            if expiry_day < notice_day:
                continue

        valid.append(row)

    return valid