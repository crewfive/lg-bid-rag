"""회사 기본 정보·등록 업종.

기본 정보(대기업 여부 등)는 고정값, 등록 업종은 data/company_industries_lgcns.csv에서
공고 게시일 당시 유효한 업종만 읽는다 (자격확인_2026 주의사항 7: 공고일 이전에 등록한 업종만 인정).
"""

from __future__ import annotations

import csv
from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

from agent.config import get_settings

_VALID_STATUS = {"", "정상", "(빈칸=유효로 봄)"}
_NO_EXPIRY = {"", "(빈칸=무기한)"}


class Industry(BaseModel):
    code: str
    name: str
    registered: date
    expires: date | None = None

    def valid_on(self, day: date) -> bool:
        return self.registered <= day and (self.expires is None or day <= self.expires)

    def label(self) -> str:
        return f"{self.name}({self.code})"


class CompanyProfile(BaseModel):
    name: str
    aliases: list[str]
    is_large_company: bool
    in_cross_shareholding_group: bool  # 상호출자제한기업집단 소속
    is_sme: bool
    annual_revenue_over_800b: bool  # 매출액 8천억원 이상
    industries: list[str]

    def to_prompt(self) -> str:
        return "\n".join(
            [
                f"- 회사명: {self.name} ({', '.join(self.aliases)})",
                f"- 대기업: {'예' if self.is_large_company else '아니오'}",
                f"- 상호출자제한기업집단 소속: {'예' if self.in_cross_shareholding_group else '아니오'}",
                f"- 중소기업 해당: {'예' if self.is_sme else '아니오'}"
                + ("" if self.is_sme else " → 공고가 참여를 중소기업으로 제한할 때만 참여 불가 (회사 사실일 뿐 공고 조건 아님)"),
                f"- 매출액 8천억원 이상: {'예' if self.annual_revenue_over_800b else '아니오'}",
                f"- 등록 업종 (공고일 기준 {len(self.industries)}개, 업종명(업종코드)): {', '.join(self.industries)}",
            ]
        )


def load_industries(path: Path) -> list[Industry]:
    with path.open(encoding="utf-8-sig") as f:
        rows = csv.DictReader(line for line in f if not line.startswith("#"))
        out = []
        for r in rows:
            if r["상태"].strip() not in _VALID_STATUS:
                continue
            expiry = r["만료일"].strip()
            out.append(
                Industry(
                    code=r["업종코드"].strip(), name=r["업종명"].strip(),
                    registered=date.fromisoformat(r["최초등록일"].strip()),
                    expires=None if expiry in _NO_EXPIRY else date.fromisoformat(expiry),
                )
            )
        return out


@lru_cache(maxsize=1)
def _industries() -> tuple[Industry, ...]:
    return tuple(load_industries(get_settings().company_csv))


def company_profile(on: date, industries: list[Industry] | None = None) -> CompanyProfile:
    """on(공고 게시일) 당시의 회사 정보."""
    rows = _industries() if industries is None else industries
    return CompanyProfile(
        name="엘지씨엔에스",
        aliases=["LG CNS", "(주)엘지씨엔에스"],
        is_large_company=True,
        in_cross_shareholding_group=True,
        is_sme=False,
        annual_revenue_over_800b=True,
        industries=[i.label() for i in rows if i.valid_on(on)],
    )
