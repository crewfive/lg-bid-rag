"""금액·세부품명 채우기: 나라장터 입찰공고정보 API(공고번호 조회). 응답은 공고별 JSON으로 캐시해 다시 부르지 않는다.

키는 호출하는 쪽이 넘긴다(환경변수 G2B_API_KEY 등). 키는 캐시·라벨에 남기지 않는다.
실패하면 status="미확인"과 이유를 남긴다. 요청 사이는 1초 이상 쉰다.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

API = "https://apis.data.go.kr/1230000/ad/BidPublicInfoService/getBidPblancListInfoServc"
KEEP = ("bidNtceNo", "bidNtceOrd", "bidNtceNm", "presmptPrce", "VAT", "asignBdgtAmt", "pubPrcrmntClsfcNm",
        "pubPrcrmntLrgClsfcNm", "bidNtceDt", "ntceInsttNm", "dminsttNm")


def _int(v):
    try:
        return int(float(v)) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def api_fetch(key: str, delay: float = 1.1):
    """공고번호 → 응답 items(필요한 칸만). 요청 사이 delay초."""
    import requests

    if delay < 1.0:
        raise ValueError("요청 사이는 1초 이상")

    def fetch(bid_no: str) -> list[dict]:
        time.sleep(delay)
        r = requests.get(API, params={"ServiceKey": key, "pageNo": 1, "numOfRows": 100, "type": "json",
                                      "inqryDiv": "2", "bidNtceNo": bid_no}, timeout=30)
        r.raise_for_status()
        items = (r.json().get("response", {}).get("body", {}) or {}).get("items") or []
        if isinstance(items, dict):
            items = [items]
        return [{k: i.get(k) for k in KEEP} for i in items if str(i.get("bidNtceNo", "")).strip() == bid_no]
    return fetch


def fill(labels: list[dict], cache_dir: str | Path, fetch=None) -> list[str]:
    """labels의 fields를 채운다. 캐시가 있으면 쓰고, 없으면 fetch(bid_no)를 부른다(fetch가 None이면 미확인).
    반환: 미확인 공고번호 목록."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    unknown = []
    for case in labels:
        bid, ordv = case["bid_no"], case["bid_ord"]
        path = cache_dir / f"{bid}.json"
        items, err = None, None
        if path.exists():
            items = json.loads(path.read_text(encoding="utf-8"))
        elif fetch is not None:
            try:
                items = fetch(bid)
                path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}"
        else:
            err = "조회 안 함"
        it = next((i for i in items or [] if i.get("bidNtceOrd") == ordv), (items or [None])[0])
        if not it:
            case["fields"] = {"status": "미확인", "reason": err or "조회 결과 없음"}
            unknown.append(bid)
            continue
        case["fields"] = {
            "status": "확인", "source": "나라장터 입찰공고 API", "matched_ord": it.get("bidNtceOrd"),
            "amount": _int(it.get("presmptPrce")), "vat": _int(it.get("VAT")), "budget": _int(it.get("asignBdgtAmt")),
            "item_name": it.get("pubPrcrmntClsfcNm") or None, "item_category": it.get("pubPrcrmntLrgClsfcNm") or None,
            "posted_at": int(str(it.get("bidNtceDt") or "")[:10].replace("-", "") or 0) or None,
        }
    return unknown
