from datetime import date

from agent.knowledge.company import Industry, company_profile, load_industries
from agent.config import get_settings


def test_csv_loads_all_valid_industries():
    rows = load_industries(get_settings().company_csv)
    codes = {i.code for i in rows}
    assert len(rows) == 33
    assert {"1468", "0036", "1169"} <= codes


def test_only_industries_registered_before_notice_date():
    rows = [
        Industry(code="1468", name="소프트웨어사업자", registered=date(2003, 1, 1)),
        Industry(code="9999", name="새 업종", registered=date(2027, 3, 1)),
        Industry(code="8888", name="만료 업종", registered=date(2000, 1, 1), expires=date(2026, 1, 1)),
    ]
    p = company_profile(date(2026, 10, 1), industries=rows)
    assert p.industries == ["소프트웨어사업자(1468)"]
    assert "공고일 기준 1개" in p.to_prompt()
