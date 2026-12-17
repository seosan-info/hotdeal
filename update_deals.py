#!/usr/bin/env python3
"""쿠팡 핫딜 사이트 데이터 생성기 — 쿠팡 파트너스 오픈 API 전용.

수집(전부 공식 오픈 API, 크롤링 없음)
  1) 골드박스          GET  .../v1/products/goldbox
  2) 카테고리별 베스트  GET  .../v1/products/bestcategories/{categoryId}
  3) 쿠팡PL            GET  .../v1/products/coupangPL
링크
  4) 딥링크            POST .../v1/deeplink   → 덕환 님(lptag=AF3458423) 단축 링크
고할인 큐레이션
  · 같은 디렉터리에 featured.json(감자 측이 확인한 20%↑ 단축 링크 목록)이 있으면
    저장 직전에 items 맨 앞에 함친다. 이 함침은 쿠팡 API 를 한 번도 부르지 않는다.
    - 상대경로 이미지(./assets/featured/…) → https://seosan-info.github.io/hotdeal/assets/featured/…
    - 실시간 목록에 같은 상품(url·id·상품명)이 있으면 실시간 price 로 덮어쓰고 discount 재계산
      (실시간 가격 ≥ 정가이면 discount 0·originalPrice 0, 20% 미만이 돼도 최신 가격 우선)
    - 중복은 실시간 쪽에서 빼고, rocket·배지·이미지는 큐레이션 카드로 옮긴다.

주의해서 처리한 것
  · 딥링크 경로는 `.../openapi/v1/deeplink` 이다. `.../v1/products/deeplink` 는 404 이며,
    이전 초안의 딥링크 변환 실패 원인이었다. 두 표기(v1 포함/미포함)를 모두 시도해
    실제로 통하는 쪽을 cache.json 에 기억한다.
  · 쿠팡 API 는 HTTP 200 이어도 body 의 rCode 가 "0" 이 아니면 실패다. 둘 다 확인한다.
  · 호출 한도를 넘기면 계정이 일시정지되므로 실행당 호출 수를 예산(기본 8회)으로 묶고,
    HTTP 429·403 또는 응답 rCode=403·429 를 만나면 재시도도 다음 엔드포인트 호출도 없이
    즉시 전체 실행을 멈추고 직전 deals.json 을 그대로 둔다(초과 3회 누적 = 계정 제한).
  · 딥링크 변환은 실행당 최대 40개(20개씩 2배치, API 상한 20개)만 하고, 이미 변환된 링크는 cache.json 과
    직전 deals.json 의 url 을 재사용해 다시 요청하지 않는다.
  · API 키는 환경변수에서만 읽고 stdout·파일 어디에도 남기지 않는다.

사용
  python update_deals.py                       # 실제 수집 → deals.json
  python update_deals.py --dry-run             # 수집·검증만, 파일 안 씀
  python update_deals.py --mock --out deals.json   # 키 없이 샘플 데이터
  python update_deals.py --selftest            # 네트워크 없이 파이프라인 자체 점검
  python update_deals.py --merge-featured-only # API 호출 0회, 기존 deals.json + featured.json 만 함침
  python update_deals.py --no-featured         # featured 함침 생략
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import pathlib
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
DEALS_PATH = ROOT / "deals.json"
CACHE_PATH = ROOT / "data" / "cache.json"
SITEMAP_PATH = ROOT / "sitemap.xml"
FEATURED_PATH = ROOT / "featured.json"     # 고할인 큐레이션 목록(감자 측 생성·갱신)

SITE_URL = "https://seosan-info.github.io/hotdeal/"
# featured.json 의 상대경로 이미지(./assets/featured/…)를 지역 사이트에서도 열리게 만드는 기준 주소
FEATURED_IMG_BASE = SITE_URL
SITE_NAME = "오늘의 핫딜"
KST = dt.timezone(dt.timedelta(hours=9))

API_HOST = os.environ.get("COUPANG_API_HOST") or "https://api-gateway.coupang.com"  # 테스트 때 가짜 서버 주소로 교체 가능
OPENAPI = "/v2/providers/affiliate_open_api/apis/openapi"
# v1 이 붙은 표기가 공식 문서 기준. 혹시 계정/시점에 따라 다르면 두 번째를 쓴다.
PRODUCT_PATHS = (f"{OPENAPI}/v1/products/{{ep}}", f"{OPENAPI}/products/{{ep}}")
DEEPLINK_PATHS = (f"{OPENAPI}/v1/deeplink", f"{OPENAPI}/deeplink")
LPTAG = "AF3458423"

UA = "hotdeal-deals/2.0 (+https://seosan-info.github.io/hotdeal/)"

# (categoryId, 쿠팡 카테고리명, 사이트 그룹)
CATEGORIES = [
    (1001, "여성패션", "패션·뷰티"),
    (1002, "남성패션", "패션·뷰티"),
    (1010, "뷰티", "패션·뷰티"),
    (1011, "출산/유아동", "출산·유아"),
    (1012, "식품", "식품·생필품"),
    (1013, "주방용품", "생활·주방"),
    (1014, "생활용품", "생활·주방"),
    (1015, "홈인테리어", "생활·주방"),
    (1016, "가전디지털", "가전·디지털"),
    (1017, "스포츠/레저", "스포츠·레저"),
    (1018, "자동차용품", "생활·주방"),
    (1019, "도서/음반/DVD", "취미·도서"),
    (1020, "완구/취미", "취미·도서"),
    (1021, "문구/오피스", "취미·도서"),
    (1024, "헬스/건강식품", "식품·생필품"),
    (1025, "국내여행", "여행"),
    (1026, "해외여행", "여행"),
    (1029, "반려동물용품", "생활·주방"),
    (1030, "유아동패션", "출산·유아"),
]
GROUPS = ["식품·생필품", "생활·주방", "가전·디지털", "패션·뷰티",
          "출산·유아", "스포츠·레저", "취미·도서", "여행", "기타"]
GROUP_BY_ID = {cid: group for cid, _, group in CATEGORIES}
GROUP_BY_NAME = {name: group for _, name, group in CATEGORIES}
# 호출 한도 보호: 카테고리는 3곳만(골드박스+3 = 상품 4회), 딥링크는 50개 1배치.
# 실행 1회 최대 호출 = 5회. 3시간 주기(하루 8회)면 하루 40회 수준으로 한도에 크게 못 미친다.
DEFAULT_CATEGORIES = [1012, 1014, 1016]

MIN_ITEMS = 5            # 이보다 적으면 직전 deals.json 을 덮어쓰지 않는다
LINK_TTL = 30 * 86400    # 단축 링크 재사용 기간
PRICE_KEEP = 40          # 상품별 가격 관측 이력 보관 수
# 쿠팡 딥링크 API 실제 상한: 1회 호출에 URL 20개까지 (초과 시 rCode=400
# "URL count should be less than or equal 20"). 50개 상한 안에서 20개씩 나눠 보낸다.
DEEPLINK_BATCH = 20      # 딥링크 1회 호출당 URL 수 (API 상한, 50 이하 유지)
MAX_LINK_ITEMS = 40      # 실행 1회당 딥링크 변환 상품 수 상한(=20개 배치 2회)
MAX_LINK_BATCHES = 2     # 실행 1회당 딥링크 배치 수 상한
MIN_CALL_GAP = float(os.environ.get("HOTDEAL_MIN_CALL_GAP", "1.5"))  # 호출 간 최소 간격(초)


# --------------------------------------------------------------------- helpers
def log(msg: str) -> None:
    stamp = dt.datetime.now(KST).strftime("%H:%M:%S")
    print(f"[{stamp}] {msg}", flush=True)


def now_kst() -> dt.datetime:
    return dt.datetime.now(KST)


def group_of(category_name: str, category_id: int | None = None) -> str:
    name = (category_name or "").strip()
    if name in GROUP_BY_NAME:
        return GROUP_BY_NAME[name]
    for cname, group in GROUP_BY_NAME.items():
        if cname.split("/")[0] in name and name:
            return group
    if category_id and category_id in GROUP_BY_ID:
        return GROUP_BY_ID[category_id]
    return "기타"


def read_json(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return default
    except Exception as exc:
        log(f"  {path.name} 읽기 실패({exc}) — 기본값으로 시작")
        return default


def write_json(path: pathlib.Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def pid_of(url: str) -> str:
    """딥링크 응답의 originalUrl 에서 상품ID 추출."""
    tail = (url or "").rstrip("/").split("?")[0].split("/")[-1]
    return tail if tail.isdigit() else ""


# ------------------------------------------------------------------ API client
class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class LimitHit(ApiError):
    """호출 한도 초과(HTTP 429·403, rCode 403·429).

    쿠팡 파트너스는 초과가 3회 누적되면 파트너스 이용이 제한되므로, 이 예외를 만나면
    재시도·다른 경로 시도·다음 엔드포인트 호출을 하지 않고 즉시 전체 실행을 멈춘다.
    deals.json·cache.json 등 어떤 파일도 쓰지 않는다.
    """


RateLimited = LimitHit  # 옛 이름 호환


class AuthError(ApiError):
    """키가 등록되지 않았거나 이 API 를 쓸 권한이 없을 때(401/403)."""


class BudgetExceeded(ApiError):
    pass


class CoupangAPI:
    """쿠팡 파트너스 오픈 API 클라이언트 (HMAC-SHA256 / CEA)."""

    def __init__(self, access: str, secret: str, budget: int = 24, sub_id: str = ""):
        self.access = access
        self.secret = secret
        self.budget = budget
        self.sub_id = sub_id
        self.calls = 0
        self._last_call = 0.0
        self._product_tpl: str | None = None
        self._deeplink_tpl: str | None = None

    # -- auth ---------------------------------------------------------------
    def _auth(self, method: str, path: str, query: str) -> str:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%y%m%dT%H%M%SZ")
        message = f"{stamp}{method}{path}{query}"
        sig = hmac.new(self.secret.encode(), message.encode(), hashlib.sha256).hexdigest()
        return (f"CEA algorithm=HmacSHA256, access-key={self.access}, "
                f"signed-date={stamp}, signature={sig}")

    # -- one HTTP round ------------------------------------------------------
    def _call(self, method: str, path: str, query: str = "", body=None) -> dict:
        if self.calls >= self.budget:
            raise BudgetExceeded(f"호출 예산 {self.budget}회를 모두 썼습니다.")
        gap = MIN_CALL_GAP - (time.time() - self._last_call)
        if gap > 0:
            time.sleep(gap)
        url = API_HOST + path + (("?" + query) if query else "")
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=raw, method=method, headers={
            "Authorization": self._auth(method, path, query),
            "Content-Type": "application/json;charset=UTF-8",
            "User-Agent": UA,
            "Accept": "application/json",
        })
        self.calls += 1
        self._last_call = time.time()
        try:
            with urllib.request.urlopen(req, timeout=25) as res:
                text = res.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            if exc.code in (429, 403):
                raise LimitHit(f"호출 한도/차단(HTTP {exc.code}) {detail}".strip(), exc.code) from None
            raise ApiError(f"HTTP {exc.code} {detail}".strip(), exc.code) from None
        except urllib.error.URLError as exc:
            raise ApiError(f"연결 실패: {exc.reason}") from None
        except TimeoutError:
            raise ApiError("응답 시간 초과") from None

        try:
            data = json.loads(text)
        except ValueError:
            raise ApiError(f"JSON 아님: {text[:120]!r}") from None
        if not isinstance(data, dict):
            raise ApiError(f"예상과 다른 응답 형식: {text[:120]!r}", 200)
        code = str(data.get("rCode", "0"))
        if code in ("403", "429"):
            raise LimitHit(f"rCode={code} {data.get('rMessage', '')}".strip(), 200, code)
        if code not in ("0", "None", ""):
            raise ApiError(f"rCode={code} {data.get('rMessage', '')}".strip(), 200, code)
        # 게이트웨이가 HTTP 200 으로 {code, message} 만 돌려주는 경우도 실패로 본다.
        if "data" not in data and str(data.get("code", "OK")).upper() not in ("OK", "0"):
            raise ApiError(f"{data.get('code')} {data.get('message', '')}".strip(),
                           200, str(data.get("code")))
        return data

    def _request(self, method: str, path: str, query: str = "", body=None,
                 tries: int = 2) -> dict:
        last: Exception | None = None
        for attempt in range(tries):
            try:
                return self._call(method, path, query, body)
            except RateLimited:
                raise
            except BudgetExceeded:
                raise
            except ApiError as exc:
                last = exc
                if exc.status in (401, 403):
                    raise AuthError(f"인증 실패(HTTP {exc.status}) — API 키가 등록되지 않았거나 권한이 없습니다.",
                                    exc.status) from None
                if exc.status in (400, 404):
                    break
                time.sleep(1.5 * (attempt + 1))
        assert last is not None
        raise last

    # -- endpoints ----------------------------------------------------------
    def _query(self, **params) -> str:
        pairs = {k: v for k, v in params.items() if v not in (None, "")}
        if self.sub_id:
            pairs.setdefault("subId", self.sub_id)
        return urllib.parse.urlencode(pairs)

    def products(self, ep: str, **params) -> list[dict]:
        query = self._query(**params)
        templates = tuple(dict.fromkeys(filter(None, (self._product_tpl, *PRODUCT_PATHS))))
        errors = []
        for tpl in templates:
            path = tpl.format(ep=ep)
            try:
                data = self._request("GET", path, query)
            except (RateLimited, BudgetExceeded):
                raise
            except ApiError as exc:
                errors.append(f"{path} → {exc}")
                if exc.status != 404:
                    raise
                continue
            self._product_tpl = tpl
            rows = data.get("data") or []
            if isinstance(rows, dict):
                rows = rows.get("productData") or []
            return [r for r in rows if isinstance(r, dict)]
        raise ApiError("상품 API 경로를 찾지 못했습니다: " + " | ".join(errors))

    def goldbox(self) -> list[dict]:
        return self.products("goldbox")

    def best(self, category_id: int) -> list[dict]:
        return self.products(f"bestcategories/{category_id}")

    def coupang_pl(self) -> list[dict]:
        return self.products("coupangPL")

    def deeplink(self, targets: list[tuple[str, str]]) -> dict[str, str]:
        """(상품ID, 원본URL) 목록 → {pid: 단축URL}. 50개 1배치, 실패 시 1회만 반으로 쪼개기."""
        todo = [(p, u) for p, u in targets if p]
        if not todo:
            return {}
        templates = tuple(dict.fromkeys(filter(None, (self._deeplink_tpl, *DEEPLINK_PATHS))))
        errors = []
        for tpl in templates:
            out: dict[str, str] = {}
            try:
                batches = 0
                for start in range(0, len(todo), DEEPLINK_BATCH):
                    if batches >= MAX_LINK_BATCHES:
                        break
                    out.update(self._deeplink_batch(tpl, todo[start:start + DEEPLINK_BATCH]))
                    batches += 1
                    time.sleep(0.5)
            except (RateLimited, BudgetExceeded):
                raise
            except ApiError as exc:
                errors.append(f"{tpl} → {exc}")
                log(f"  딥링크 경로 {tpl} 실패 — {exc}")
                if exc.status != 404:
                    raise
                continue
            self._deeplink_tpl = tpl
            if out:
                log(f"  딥링크 경로 사용: {tpl}")
            return out
        raise ApiError("딥링크 API 경로를 찾지 못했습니다: " + " | ".join(errors))

    def _deeplink_batch(self, path: str, pairs: list[tuple[str, str]], depth: int = 0) -> dict:
        """딥링크 1회 호출. 실패하면 로그를 남기고 한 단계만 반으로 쪼개 재시도한다.

        입력 URL은 상품번호만 있는 기본 상품 주소를 쓴다. 상품 API의 productUrl 은
        itemId·추적 파라미터가 붙어 있어 딥링크 API가 rCode=400 "url convert failed"로 거부한다.
        """
        urls = [f"https://www.coupang.com/vp/products/{p}" for p, _ in pairs]
        body: dict = {"coupangUrls": urls}
        if self.sub_id:
            body["subId"] = self.sub_id
        try:
            data = self._request("POST", path, "", body)
        except (BudgetExceeded, LimitHit):
            raise
        except ApiError as exc:
            if exc.status == 404:
                raise  # 경로 자체가 틀린 경우 — 쪼개 봐야 소용없다
            log(f"  딥링크 {len(urls)}건 실패 — {exc} (예: {urls[0]})")
            if len(pairs) > 1 and depth < 1:
                half = len(pairs) // 2
                merged = self._deeplink_batch(path, pairs[:half], depth + 1)
                merged.update(self._deeplink_batch(path, pairs[half:], depth + 1))
                return merged
            return {}
        rows = data.get("data")
        if isinstance(rows, dict):
            rows = rows.get("data") or [rows]
        if not isinstance(rows, list):
            rows = []
        made: dict[str, str] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            pid = pid_of(row.get("originalUrl", ""))
            short = row.get("shortenUrl") or row.get("shortUrl") or ""
            if pid and short.startswith("http"):
                made[pid] = short
        if not made:
            # 무음 실패를 남기지 않는다: 응답 모양을 로그로 남긴다(링크·상품 정보뿐, 키 없음).
            log(f"  딥링크 응답 해석 0건 — rCode={data.get('rCode')!r} keys={sorted(data)[:6]} "
                f"data형={type(data.get('data')).__name__} 예={str(rows[:1])[:180]}")
        return made


# --------------------------------------------------------------- price history
def update_prices(cache: dict, items: dict[str, dict]) -> None:
    """관측 가격 이력으로 최저가·할인율을 계산한다(크롤링 대신 우리 관측값)."""
    prices = cache.setdefault("prices", {})
    ts = int(time.time())
    for pid, item in items.items():
        price = int(item.get("price") or 0)
        if price <= 0:
            continue
        rec = prices.setdefault(pid, {"hist": []})
        hist = rec.get("hist") or []
        if not hist or hist[-1][1] != price:
            hist.append([ts, price])
        rec["hist"] = hist[-PRICE_KEEP:]
        values = [v for _, v in rec["hist"]]
        rec["min"] = min(values)
        rec["max"] = max(values)
        rec["last"] = price
        rec["ts"] = ts


def apply_price_signals(item: dict, prices: dict) -> None:
    pid = item["id"]
    rec = (prices.get(pid) or {})
    hist = rec.get("hist") or []
    price = item["price"]
    api_original = int(item.get("originalPrice") or 0)
    observed_max = int(rec.get("max") or 0)
    original = max(api_original, observed_max if observed_max > price else 0)
    item["originalPrice"] = original if original > price else 0
    if item["originalPrice"]:
        item["discount"] = max(0, min(99, round((1 - price / item["originalPrice"]) * 100)))
    else:
        item["discount"] = 0
    # 가격을 3회 이상 관측했고 지금이 그중 가장 싸면 '관측 최저' (쿠팡 전체 역대가 주장은 하지 않는다)
    if len(hist) >= 3 and price <= int(rec.get("min") or price) and int(rec.get("max") or 0) > price:
        item["badges"] = sorted(set(item["badges"]) | {"관측최저"})
        item["lowestObserved"] = True


def prune_cache(cache: dict, keep_days: int = 60) -> None:
    """오래된 가격 이력·링크를 정리해 cache.json 이 무한정 커지지 않게 한다."""
    limit = int(time.time()) - keep_days * 86400
    prices = cache.get("prices") or {}
    fresh = {pid: rec for pid, rec in prices.items() if int(rec.get("ts") or 0) >= limit}
    if len(fresh) > 3000:
        fresh = dict(sorted(fresh.items(), key=lambda kv: kv[1].get("ts", 0), reverse=True)[:3000])
    cache["prices"] = fresh
    links = cache.get("links") or {}
    if len(links) > 4000:
        cache["links"] = dict(sorted(links.items(), key=lambda kv: kv[1].get("ts", 0),
                                     reverse=True)[:4000])


# --------------------------------------------------------------------- builder
def normalize(prod: dict, source: str, rank: int, category_id: int | None = None) -> dict | None:
    pid = str(prod.get("productId") or "").strip()
    name = (prod.get("productName") or "").strip()
    try:
        price = int(prod.get("productPrice") or 0)
    except (TypeError, ValueError):
        price = 0
    if not pid.isdigit() or not name or price <= 0:
        return None
    image = (prod.get("productImage") or "").strip()
    if image.startswith("//"):
        image = "https:" + image
    if not image.startswith("https://"):
        image = ""
    cat_name = (prod.get("categoryName") or "").strip()
    return {
        "id": pid,
        "name": name[:140],
        "price": price,
        "originalPrice": int(prod.get("originalPrice") or 0),
        "discount": 0,
        "image": image,
        "category": cat_name,
        "group": group_of(cat_name, category_id),
        "badges": ["골드박스"] if source == "goldbox" else (["쿠팡PL"] if source == "coupangPL" else []),
        "rocket": bool(prod.get("isRocket")),
        "freeShipping": bool(prod.get("isFreeShipping")),
        "source": source,
        "rank": rank,
        "url": "",
        # 딥링크 입력용 원본 상품 URL (API 가 주면 그대로 쓰고, 없으면 상품ID로 만든다)
        "productUrl": (prod.get("productUrl") or "").strip(),
    }


def merge_items(items: dict[str, dict], prod: dict, source: str, rank: int,
                category_id: int | None = None) -> None:
    new = normalize(prod, source, rank, category_id)
    if not new:
        return
    old = items.get(new["id"])
    if old:
        old["badges"] = sorted(set(old["badges"]) | set(new["badges"]))
        old["rocket"] = old["rocket"] or new["rocket"]
        old["freeShipping"] = old["freeShipping"] or new["freeShipping"]
        if new["image"] and not old["image"]:
            old["image"] = new["image"]
        if new["category"] and not old["category"]:
            old["category"] = new["category"]
            old["group"] = new["group"]
        if new["source"] == "goldbox":
            old["source"] = "goldbox"
        return
    items[new["id"]] = new


# --------------------------------------------------- 노출 순위(수요 높은 품목 우선)
# 잘 팔리고 회전이 빠른 생필품·식품·육아·생활소모품을 최상단에 두고,
# 10만 원 이상 고가 상품과 특수 영양제·잡화는 뒤로 내린다.
ESSENTIAL_WORDS = (
    "물티슈", "티슈", "휴지", "화장지", "키친타월", "세제", "세탁", "섬유유연제",
    "건전지", "봉투", "기저귀", "생수", "샘물", "우유", "계란", "대란", "라면",
    "과자", "간식", "음료", "커피", "치약", "칫솔", "바디워시", "샴푸", "비누",
    "주방세제", "수세미", "행주", "쌀", "김치", "두부", "양파", "감자", "고추",
    "양배추", "애호박", "마늘", "대파", "딸기", "과일", "채소", "필터", "면도",
    "핸드워시", "마스크", "수건",
)
ESSENTIAL_GROUPS = ("식품·생필품", "출산·유아", "생활·주방")
PREMIUM_WORDS = ("영양제", "피크노제놀", "콜라겐", "비타민", "오메가", "유산균",
                 "프로바이오틱", "홍삼", "루테인", "마그네슘", "단백질", "보조제")


def demand_score(item: dict) -> int:
    """노출 우선순위 점수(높을수록 위) — 로켓·골드박스, 3만 원 이하, 생필품 여부."""
    price = int(item.get("price") or 0)
    name = str(item.get("name") or "")
    group = str(item.get("group") or "")
    score = 0
    if item.get("rocket"):
        score += 3
    if item.get("source") == "goldbox" or "골드박스" in (item.get("badges") or []):
        score += 2
    if 0 < price <= 30000:
        score += 3
    elif price > 100000:
        score -= 6          # 10만 원 이상 고가 상품은 뒤로
    if group in ESSENTIAL_GROUPS or any(w in name for w in ESSENTIAL_WORDS):
        score += 4
    if any(w in name for w in PREMIUM_WORDS):
        score -= 4          # 특수·비인기 영양제류는 뒤로
    return score


def rank_key(item: dict) -> tuple:
    order = {"goldbox": 0, "coupangPL": 1, "best": 2}
    return (-demand_score(item), order.get(item.get("source"), 3),
            -int(item.get("discount") or 0), item.get("rank", 99), item.get("name", ""))


def recount(items: list[dict]) -> tuple[dict, dict]:
    """합쳐진 목록 하나로 counts·groups 를 처음부터 다시 센다."""
    groups = {g: 0 for g in GROUPS}
    for item in items:
        group = item.get("group") if item.get("group") in GROUPS else "기타"
        groups[group] = groups.get(group, 0) + 1
    counts = {
        "total": len(items),
        "goldbox": sum(1 for i in items if "골드박스" in (i.get("badges") or [])),
        "coupangPL": sum(1 for i in items if "쿠팡PL" in (i.get("badges") or [])),
        "best": sum(1 for i in items if i.get("source") == "best"),
        "bestPrice": sum(1 for i in items if i.get("lowestObserved")),
        "featured": sum(1 for i in items if i.get("featured")),
    }
    return counts, groups


def featured_first(items: list[dict]) -> list[dict]:
    """featured(큐레이션) 항목을 featuredRank 순서로 맨 앞에, 나머지는 노출 순위대로."""
    feats = sorted((i for i in items if i.get("featured")),
                   key=lambda i: (int(i.get("featuredRank") or 999), -int(i.get("discount") or 0),
                                  i.get("name", "")))
    rest = sorted((i for i in items if not i.get("featured")), key=rank_key)
    return feats + rest


# ------------------------- 맨 위 12개: 골드박스·베스트 6 + 큐레이션 6 (2026-12-17 개정)
# 실시간핫딜 맨 위는 "매일 바뀌는 골드박스·베스트(생필품·실수요) 6개"와
# "고정 인기 생필품(큐레이션) 6개"로 채우되, **할인율 20% 미만 상품은 맨 위에 올리지 않는다**.
# 쿠팡 오픈 API 는 정가(originalPrice)를 주지 않는 상품이 많아 `best` 의 상당수가 0~4% 로
# 찍히는데, 그런 상시 정가 상품이 상단을 차지해 "진짜 핫딜이 없다"는 지적을 받아(2026-12-17)
# 최소 할인율을 걸고, 골드박스·베스트 후보가 모자라면 큐레이션 고할인 상품으로 채운다.
# 새 API 호출은 없다 — 이미 받아 둔 상품 중에서 고르고 순서만 정한다(한도 영향 0).
TOP_SLOTS = 12              # 맨 위에 노출할 칸 수(지역 사이트 탭도 앞 12개를 그린다)
TOP_DAILY = 6               # 그중 골드박스·베스트에서 매일 새로 고르는 칸
TOP_CURATED = 6             # 그중 고정 인기 생필품(큐레이션) 칸
DAILY_MIN_DISCOUNT = 20     # 맨 위 후보의 최소 할인율(%). 저할인 best·goldbox 는 상단에서 뺀다
DAILY_MIN_PRICE = 3000      # 1~2천 원대 초저가 소모품은 맨 위에 올리지 않는다
DAILY_MAX_PRICE = 60000     # 6만 원 넘는 고가 상품도 맨 위에는 두지 않는다
DAILY_GROUPS = ("식품·생필품", "생활·주방", "가전·디지털", "출산·유아")
DAILY_CATEGORIES = ("식품", "로켓프레시", "생활용품", "주방용품", "출산/유아", "가전디지털")
# 엉뚱한 잡화·장식·전자 액세서리·계절 장식은 맨 위에서 뺀다.
DAILY_SKIP_WORDS = ("깔창", "슬리퍼", "운동화", "신발", "가제", "손수건", "스티커", "완구",
                    "장난감", "트리", "방풍비닐", "침대패드", "이불", "쿠션", "거치대", "차량",
                    "마우스", "키보드", "에어팟", "이어폰", "메모리", "케이블", "충전기", "어댑터",
                    "고데기", "전기요", "커피머신", "식기세트")
# 같은 품목이 6칸을 다 차지하지 않도록 품목 분류를 하나씩만 쓴다(위에서부터 먼저 매칭).
DAILY_CLASS = (
    ("화장지", r"화장지|키친타월|휴지|티슈"),
    ("세제", r"세제|세탁"),
    ("섬유유연제", r"유연제"),
    ("치약", r"치약"),
    ("칫솔", r"칫솔"),
    ("주방세제", r"주방세제|식기세척기"),
    ("계란", r"계란|대란|특란|달걀|구운란|왕란"),
    ("우유·유제품", r"우유|요거트|치즈"),
    ("과일", r"딸기|귤|사과|바나나|포도|과일|베리"),
    ("채소", r"양파|감자|마늘|대파|양배추|브로콜리|파프리카|버섯|채소|당근|나물|알배기"),
    ("김·반찬", r"명란|훈제|닭가슴살|흑돼지|불고기|장조림"),
    ("간편식", r"밥|와플|쿠키|만두|피자|떡"),
    ("생수·음료", r"생수|샘물|음료|주스|토마토의힘"),
    ("기저귀·봉투", r"기저귀|매직캔|이지캔|리필봉투|배변|턱받이"),
    ("주방용품", r"수저|프라이팬|냄비|식기|트레이|도마|주전자"),
    ("생활용품", r"멀티탭|건전지|전구|수납|정리함"),
    ("가전소모품", r"필터"),
    ("소형가전", r"에어프라이어|전자레인지|믹서|블렌더"),
    ("뷰티", r"로션|크림|클렌징|샴푸"),
)
# 회전이 빠른 생필품일수록 맨 위에 (매일 보는 사람이 바로 쓸 수 있는 것)
DAILY_CLASS_BONUS = {
    "화장지": 3, "세제": 3, "섬유유연제": 3, "치약": 3, "칫솔": 3, "주방세제": 3,
    "계란": 3, "우유·유제품": 3, "과일": 3, "채소": 2, "김·반찬": 2,
    "가전소모품": 2, "생활용품": 1, "주방용품": 1, "소형가전": 1, "생수·음료": 1,
    "간편식": 1, "기저귀·봉투": 1,
}
# 고정 인기 생필품 6종(큐레이션 featured.json). 새 큐레이션이 들어와도 이 6종은 그대로 둔다.
CURATED_TOP_IDS = (
    "f-naturelove-baby-detergent",     # 네이쳐러브메레 유아세제 1.3L 8개
    "f-persil-capsule",                # 퍼실 디스크 캡슐세제 26개입
    "f-snuggle-softener",              # 스너글 섬유유연제 2.6L 2개
    "f-2080-toothpaste",               # 2080 잇몸치약 10개
    "f-pril-dishsoap",                 # 프릴 베이킹소다 주방세제 700ml 2개
    "f-dahyang-duck",                  # 다향 훈제 오리 슬라이스 600g
)


def daily_class(name: str) -> str:
    flat = re.sub(r"\s+", "", str(name or ""))
    for label, pattern in DAILY_CLASS:
        if re.search(pattern, flat):
            return label
    return "기타"


def daily_pick_ok(item: dict) -> bool:
    """골드박스·베스트에서 맨 위 후보로 쓸 수 있는 상품인지(실수요 + 가격대 + 고할인)."""
    if item.get("featured"):
        return False
    if item.get("source") not in ("goldbox", "best"):
        return False
    # 0~4% 짜리 상시 정가 상품(정가 정보가 없어 할인이 찍히지 않은 best)은 맨 위에 올리지 않는다.
    if int(item.get("discount") or 0) < DAILY_MIN_DISCOUNT:
        return False
    if item.get("group") not in DAILY_GROUPS:
        return False
    if (item.get("category") or "") not in DAILY_CATEGORIES:
        return False
    price = int(item.get("price") or 0)
    if not (DAILY_MIN_PRICE <= price <= DAILY_MAX_PRICE):
        return False
    name = str(item.get("name") or "")
    if any(word in name for word in DAILY_SKIP_WORDS):
        return False
    if any(word in name for word in PREMIUM_WORDS):
        return False
    if not str(item.get("url") or "").startswith("http"):
        return False
    return True


def daily_score(item: dict) -> int:
    """맨 위 후보 점수 — 수요 점수 + 할인율 단계 가점 + 실사용 가격대 + 생필품 품목 가중."""
    score = demand_score(item)
    price = int(item.get("price") or 0)
    if 5000 <= price <= 30000:
        score += 2
    elif price < 5000:
        score -= 2
    # 예전에는 '할인이 있으면 +2' 였는데, 1% 할인과 50% 할인이 같은 점수를 받아 저할인이 상단에 섞였다.
    disc = int(item.get("discount") or 0)
    if disc >= 50:
        score += 10
    elif disc >= 40:
        score += 8
    elif disc >= 30:
        score += 6
    elif disc >= 20:
        score += 4
    score += DAILY_CLASS_BONUS.get(daily_class(item.get("name")), 0)
    return score


def pick_daily(items: list[dict], n: int = TOP_DAILY, skip_classes=()) -> list[dict]:
    """골드박스·베스트에서 생필품 6개를 고른다(할인율 높은 순, 품목 중복 없이)."""
    cands = [i for i in items if daily_pick_ok(i)]
    # 할인율 내림차순이 1순위 — 같은 할인율이면 daily_score(수요·품목) 로 줄을 세운다.
    cands.sort(key=lambda i: (-int(i.get("discount") or 0), -daily_score(i),
                              int(i.get("price") or 0), str(i.get("name") or "")))
    out: list[dict] = []
    used = set(skip_classes)
    for item in cands:
        label = daily_class(item.get("name"))
        # '기타' 는 품목 분류가 안 된 다른 상품들이라 여러 칸을 쓸 수 있게 둔다(고할인 후보가 적은 날 대비).
        if label != "기타" and label in used:
            continue
        used.add(label)
        out.append(item)
        if len(out) >= n:
            break
    return out


def pick_top_fill(items: list[dict], taken_ids: set, need: int, skip_classes=()) -> list[dict]:
    """골드박스·베스트 고할인 후보가 모자랄 때 큐레이션(featured) 고할인 순으로 맨 위 칸을 채운다.

    상단 12칸을 비우거나 저할인 상품으로 메우는 대신, 이미 확인된 고할인 큐레이션으로 채워
    "맨 위는 전부 진짜 핫딜" 이 되게 한다. 새 API 호출은 없다(호출 0회).
    """
    if need <= 0:
        return []
    cands = [i for i in items
             if i.get("featured") and id(i) not in taken_ids
             and int(i.get("discount") or 0) >= DAILY_MIN_DISCOUNT
             and str(i.get("url") or "").startswith("http")]
    cands.sort(key=lambda i: (-int(i.get("discount") or 0), int(i.get("featuredRank") or 999),
                              int(i.get("price") or 0), str(i.get("name") or "")))
    out: list[dict] = []
    used = set(skip_classes)
    brands: set[str] = set()
    for item in cands:
        if len(out) >= need:
            break
        label = daily_class(item.get("name"))
        if label != "기타" and label in used:
            continue
        name = str(item.get("name") or "").strip()
        brand = re.sub(r"[^0-9A-Za-z가-힣]", "", name.split(" ")[0]) if name else ""
        if brand and brand in brands:
            continue                  # 같은 브랜드 상품이 맨 위를 여러 칸 차지하지 않도록
        used.add(label)
        if brand:
            brands.add(brand)
        out.append(item)
    return out


def pick_curated(items: list[dict], n: int = TOP_CURATED) -> list[dict]:
    """고정 인기 생필품 6종 — 지정한 id 를 먼저, 모자라면 featuredRank 순으로 채운다.

    실시간 가격 확인으로 할인율이 20% 아래로 내려간 큐레이션은 맨 위에 올리지 않는다.
    """
    feats = [i for i in items if i.get("featured")
             and int(i.get("discount") or 0) >= DAILY_MIN_DISCOUNT]
    by_id = {str(i.get("id") or ""): i for i in feats}
    out = [by_id[key] for key in CURATED_TOP_IDS if key in by_id]
    if len(out) < n:
        picked = {id(i) for i in out}
        for item in sorted(feats, key=lambda i: int(i.get("featuredRank") or 999)):
            if len(out) >= n:
                break
            if id(item) in picked:
                continue
            out.append(item)
            picked.add(id(item))
    return out[:n]


def compose_top(items: list[dict]) -> list[dict]:
    """맨 위 12칸을 다시 세운다 — 실시간 고할인 + 고정 큐레이션, 할인율 내림차순.

    · 실시간(골드박스·베스트)은 할인율 20% 이상만 올리고(daily_pick_ok), 모자라면
      큐레이션 고할인 순으로 채운다(pick_top_fill) — 0~4% 저할인 상품은 맨 위에 남지 않는다.
    · 칸의 구성은 그대로 6(실시간)+6(고정 생필품)이고, 순서만 할인율 높은 순으로 잡는다.
    각 항목에 top / topRank 를 붙여 hotdeal/index.html 이 그 순서를 그대로 쓰게 하고,
    지역 사이트 탭은 deals.json 의 items 배열 순서를 그대로 읽으므로 같은 순서가 반영된다.
    """
    for item in items:
        item.pop("top", None)
        item.pop("topRank", None)

    curated = pick_curated(items)
    daily = pick_daily(items, skip_classes={daily_class(i.get("name")) for i in curated})
    if len(daily) < TOP_DAILY:
        taken = {id(i) for i in daily + curated}
        daily += pick_top_fill(items, taken, TOP_DAILY - len(daily),
                               skip_classes={daily_class(i.get("name")) for i in curated + daily})

    top = daily + curated
    # 할인율 내림차순 — 같은 할인율이면 매일 바뀌는 실시간 딜을 먼저, 그다음 가격·이름 순.
    top.sort(key=lambda i: (-int(i.get("discount") or 0), 1 if i.get("featured") else 0,
                            int(i.get("price") or 0), str(i.get("name") or "")))
    top = top[:TOP_SLOTS]

    top_ids = {id(i) for i in top}
    rest = featured_first([i for i in items if id(i) not in top_ids])
    for rank, item in enumerate(top, 1):
        item["top"] = True
        item["topRank"] = rank
    return top + rest


def build_doc(items: list[dict], *, mode: str, api_calls: int, warnings: list[str],
              started: float) -> dict:
    now = now_kst()
    items = compose_top(items)
    counts, groups = recount(items)
    return {
        "schema": 2,
        "site": {"name": SITE_NAME, "url": SITE_URL, "lptag": LPTAG},
        "mode": mode,
        "source": "coupang-partners-open-api",
        "generatedAt": now.isoformat(timespec="seconds"),
        "updatedAt": now.isoformat(timespec="seconds"),
        "updatedLabel": f"{now.year}년 {now.month:02d}월 {now.day:02d}일 {now:%H:%M}",
        "counts": counts,
        "groups": groups,
        "warnings": warnings,
        "apiCalls": api_calls,
        "elapsedSec": round(time.time() - started, 1),
        "items": items,
    }


# ------------------------------------------- 고할인 큐레이션(featured) 병합
# featured.json(감자 측이 이미 확인한 단축 링크·가격) 을 deals.json 의 items 맨 앞에 얹는다.
#   · 상대경로 이미지(./assets/…)는 절대 URL 로 바꿔야 지역 사이트에서도 뜬다.
#   · 같은 상품이 실시간 목록에도 있으면 실시간 API 의 price 로 덮어쓰고 discount 를 다시 계산한다.
#   · 이 병합은 어떤 쿠팡 API 도 부르지 않는다(호출 0회).
def _url_key(url) -> str:
    return str(url or "").strip().lower().rstrip("/")


def _name_key(name) -> str:
    return re.sub(r"[\s\u00b7\-_,\(\)\[\]/]+", "", str(name or "").lower())


def abs_featured_image(url) -> str:
    """./assets/featured/a.jpg → https://seosan-info.github.io/hotdeal/assets/featured/a.jpg"""
    u = str(url or "").strip()
    if not u:
        return ""
    if u.startswith("./"):
        return FEATURED_IMG_BASE + u[2:]
    if u.startswith("assets/"):
        return FEATURED_IMG_BASE + u
    if u.startswith("//"):
        return "https:" + u
    return u


def normalize_featured(raw_items) -> list[dict]:
    """featured.json 의 items 를 deals.json 항목 형식으로 다듬는다(원본은 건드리지 않음)."""
    out: list[dict] = []
    for raw in raw_items or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or raw.get("title") or "").strip()
        url = str(raw.get("url") or raw.get("link") or "").strip()
        try:
            price = int(raw.get("price") or 0)
        except (TypeError, ValueError):
            price = 0
        if not name or price <= 0 or not url.startswith("https://"):
            continue                      # 이름·가격·링크가 없으면 카드로 못 쓰므로 뺀다
        item = dict(raw)
        item["name"] = name[:140]
        item["price"] = price
        for key, default in (("originalPrice", 0), ("discount", 0)):
            try:
                item[key] = int(raw.get(key) or default)
            except (TypeError, ValueError):
                item[key] = default
        if item["originalPrice"] < 0:
            item["originalPrice"] = 0
        item["discount"] = max(0, min(100, item["discount"]))
        item["image"] = abs_featured_image(raw.get("image") or raw.get("imageUrl") or raw.get("thumbnail"))
        item["group"] = raw.get("group") if raw.get("group") in GROUPS else "기타"
        item["badges"] = [str(b) for b in (raw.get("badges") or []) if isinstance(b, str)]
        item["rocket"] = bool(raw.get("rocket"))
        item["freeShipping"] = bool(raw.get("freeShipping"))
        item["url"] = url
        item["source"] = str(raw.get("source") or "featured")
        item["featured"] = True
        if not item.get("id"):
            item["id"] = "f-" + (_name_key(name)[:32] or "item")
        out.append(item)
    return out


def load_featured_items(path: pathlib.Path | None = None) -> list[dict]:
    """featured.json 이 없거나 비었으면 빈 목록(병합 없이 그대로 진행)."""
    data = read_json(path or FEATURED_PATH, None)
    if not data:
        return []
    raw = data.get("items") if isinstance(data, dict) else data
    return normalize_featured(raw)


def apply_live_price(item: dict, price, as_of: str = "") -> bool:
    """같은 상품이 실시간 목록에 있으면 그 가격을 쓰고, 큐레이션 정가 대비 할인율을 다시 계산한다."""
    try:
        new_price = int(price or 0)
    except (TypeError, ValueError):
        return False
    if new_price <= 0:
        return False
    orig = int(item.get("originalPrice") or 0)
    if as_of:
        item["asOf"] = as_of       # 카드에 뜨는 '확인가' 기준 날짜 = 실시간 가격을 확인한 날
    item["apiPrice"] = new_price
    item["price"] = new_price
    item["priceSource"] = "live-api"
    if orig > new_price:
        item["originalPrice"] = orig
        item["discount"] = int(round((1 - new_price / orig) * 100))
    else:
        # 실시간 가격이 정가 이상이면 할인 표시를 지운다(할인율이 20% 아래로 내려가도 최신 가격 우선)
        item["originalPrice"] = 0
        item["discount"] = 0
    return True


def merge_featured(featured: list[dict], live_items: list[dict], *, as_of: str = "") -> tuple[list[dict], dict]:
    """featured 를 맨 앞에 두고, 실시간 목록의 중복 상품은 가격·배지 정보만 옮긴 뒤 뺀다."""
    stats = {"featured": 0, "priceUpdated": 0, "duplicatesRemoved": 0}
    by_url: dict[str, dict] = {}
    by_id: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    feats: list[dict] = []
    for item in featured:
        u, i, n = _url_key(item.get("url")), str(item.get("id") or ""), _name_key(item.get("name"))
        if (u and u in by_url) or (i and i in by_id) or (n and n in by_name):
            continue                  # featured 끼리도 같은 상품이면 한 번만
        if u:
            by_url[u] = item
        if i:
            by_id[i] = item
        if n:
            by_name[n] = item
        feats.append(item)

    rest: list[dict] = []
    for item in live_items:
        if not isinstance(item, dict):
            continue
        u, i, n = _url_key(item.get("url")), str(item.get("id") or ""), _name_key(item.get("name"))
        hit = (by_url.get(u) if u else None) or (by_id.get(i) if i else None) or (by_name.get(n) if n else None)
        if hit is None:
            rest.append(item)
            continue
        stats["duplicatesRemoved"] += 1
        if apply_live_price(hit, item.get("price"), as_of):
            stats["priceUpdated"] += 1
        hit["rocket"] = bool(hit.get("rocket")) or bool(item.get("rocket"))
        hit["freeShipping"] = bool(hit.get("freeShipping")) or bool(item.get("freeShipping"))
        merged_badges = list(hit.get("badges") or [])
        for badge in item.get("badges") or []:
            if badge not in merged_badges:
                merged_badges.append(badge)
        hit["badges"] = merged_badges
        hit["apiId"] = item.get("id")
        if not hit.get("image") and item.get("image"):
            hit["image"] = item["image"]
    stats["featured"] = len(feats)
    return feats + rest, stats


def merge_featured_doc(doc: dict, featured_items: list[dict], *, as_of: str = "") -> dict:
    """완성된 deals 문서에 featured 를 맨 위로 합치고 counts·groups 를 합쳐진 결과로 다시 센다."""
    if not featured_items:
        return doc
    out = dict(doc)
    # featured.json 이 정본이다. 이미 합쳐져 있던 featured 항목은 버리고 featured.json 으로 다시 채운다
    # (그래야 다시 돌려도 중복·가격 갱신 집계가 부풀지 않고, 큐레이션에서 빠진 상품도 같이 빠진다).
    # 대신 직전에 실시간 가격·배지를 옮겨 둔 기록은 아래에서 새 항목으로 이어받는다.
    prior: dict[str, dict] = {}
    base_items: list[dict] = []
    for item in out.get("items") or []:
        if not isinstance(item, dict):
            continue
        if item.get("featured"):
            for key in (_url_key(item.get("url")), str(item.get("id") or ""), _name_key(item.get("name"))):
                if key:
                    prior.setdefault(key, item)
        else:
            base_items.append(item)
    merged, stats = merge_featured(featured_items, base_items, as_of=as_of)

    carried = 0
    for item in merged:
        if not item.get("featured") or item.get("priceSource") == "live-api":
            continue                     # 이번에 실시간 가격을 받았으면 그대로 쓴다
        old = (prior.get(_url_key(item.get("url"))) or prior.get(str(item.get("id") or ""))
               or prior.get(_name_key(item.get("name"))))
        if old and old.get("priceSource") == "live-api":
            item["price"] = int(old.get("price") or item.get("price") or 0)
            item["originalPrice"] = int(old.get("originalPrice") or 0)
            item["discount"] = int(old.get("discount") or 0)
            item["priceSource"] = "live-api"
            if old.get("apiPrice"):
                item["apiPrice"] = old["apiPrice"]
            if old.get("apiId"):
                item["apiId"] = old["apiId"]
            if old.get("asOf"):
                item["asOf"] = old["asOf"]
            item["rocket"] = bool(item.get("rocket")) or bool(old.get("rocket"))
            item["freeShipping"] = bool(item.get("freeShipping")) or bool(old.get("freeShipping"))
            badges = list(item.get("badges") or [])
            for badge in old.get("badges") or []:
                if badge not in badges:
                    badges.append(badge)
            item["badges"] = badges
            carried += 1
    stats["carriedFromPrevious"] = carried

    merged = compose_top(merged)
    out["items"] = merged
    out["counts"], out["groups"] = recount(merged)
    out["featured"] = {
        "count": stats["featured"],
        "priceUpdated": stats["priceUpdated"],
        "duplicatesRemoved": stats["duplicatesRemoved"],
        "carriedFromPrevious": carried,
        "asOf": as_of,
        "apiCalls": 0,
    }
    return out


# ------------------------------------------------------------------ validation
REQUIRED_ITEM = ("id", "name", "price", "image", "group", "badges", "url")


def validate_doc(doc: dict) -> list[str]:
    errs: list[str] = []
    for key in ("schema", "mode", "generatedAt", "updatedLabel", "counts", "items"):
        if key not in doc:
            errs.append(f"문서에 {key} 없음")
    items = doc.get("items") or []
    if not isinstance(items, list):
        return errs + ["items 가 배열이 아님"]
    seen = set()
    for idx, item in enumerate(items):
        for key in REQUIRED_ITEM:
            if key not in item:
                errs.append(f"items[{idx}] 에 {key} 없음")
        if item.get("id") in seen:
            errs.append(f"상품ID 중복: {item.get('id')}")
        seen.add(item.get("id"))
        if not isinstance(item.get("price"), int) or item["price"] <= 0:
            errs.append(f"items[{idx}] 가격 이상: {item.get('price')!r}")
        if item.get("group") not in GROUPS:
            errs.append(f"items[{idx}] 그룹 미정의: {item.get('group')!r}")
        if item.get("url") and not str(item["url"]).startswith("https://"):
            errs.append(f"items[{idx}] 링크 형식 오류")
    if doc.get("counts", {}).get("total") != len(items):
        errs.append("counts.total 과 items 수 불일치")
    if (doc.get("counts", {}).get("featured") or 0) != sum(1 for i in items if i.get("featured")):
        errs.append("counts.featured 와 featured 항목 수 불일치")
    plain_seen = False
    for idx, item in enumerate(items):
        if item.get("featured"):
            if item.get("top"):
                continue          # 맨 위 12칸은 골드박스·베스트와 교차 배치라 예외
            if plain_seen:
                errs.append(f"items[{idx}] featured 항목이 맨 앞에 있지 않음")
                break
            if item.get("image") and not str(item["image"]).startswith("https://"):
                errs.append(f"items[{idx}] featured 이미지가 상대경로: {item.get('image')!r}")
        else:
            if item.get("top"):
                continue          # 맨 위 12칸 중 골드박스·베스트 몫
            plain_seen = True
    # 맨 위 12칸은 비어 있거나 1..12 로 끊김 없이 채워져야 한다.
    ranks = sorted(int(i.get("topRank") or 0) for i in items if i.get("top"))
    if ranks and ranks != list(range(1, len(ranks) + 1)):
        errs.append(f"topRank 가 1..{len(ranks)} 가 아님: {ranks}")
    return errs


# ------------------------------------------------------------------- sample
SAMPLE_ITEMS = [
    ("무선 블루투스 이어폰 노이즈캔슬링", "가전디지털", "가전·디지털", 39900, 59900, 33, ["골드박스"], True),
    ("국내산 포기김치 5kg", "식품", "식품·생필품", 21900, 27900, 22, ["골드박스"], True),
    ("3중 스테인리스 프라이팬 28cm", "주방용품", "생활·주방", 18900, 24900, 24, [], True),
    ("호텔 수건 40수 10장 세트", "생활용품", "생활·주방", 15900, 19900, 20, ["쿠팡PL"], True),
    ("고속 충전 보조배터리 20000mAh", "가전디지털", "가전·디지털", 16900, 25900, 35, ["관측최저"], True),
    ("냉동 삼겹살 1kg 구이용", "식품", "식품·생필품", 12900, 16900, 24, ["골드박스"], True),
    ("아기 물티슈 100매 10팩", "출산/유아동", "출산·유아", 9900, 12900, 23, [], True),
    ("캠핑 접이식 의자 경량", "스포츠/레저", "스포츠·레저", 22900, 32900, 30, ["관측최저"], False),
    ("데일리 크림 50ml 수분 보습", "뷰티", "패션·뷰티", 11900, 19000, 37, ["쿠팡PL"], False),
    ("남성 데일리 셔츠 긴팔", "남성패션", "패션·뷰티", 15900, 19900, 20, [], False),
    ("도톰한 무지 양말 10켤레", "패션잡화", "패션·뷰티", 8900, 12000, 26, [], True),
    ("헬스 단백질 프로틴 2kg", "헬스/건강식품", "식품·생필품", 34900, 45000, 22, [], True),
    ("원목 3단 서랍 수납장", "홈인테리어", "생활·주방", 44900, 59900, 25, [], False),
    ("무선 청소기 헤드 교체 필터", "생활용품", "생활·주방", 9900, 15000, 34, [], True),
    ("초등 저학년 전집 동화 30권", "도서/음반/DVD", "취미·도서", 29900, 39000, 23, [], False),
    ("유아 원목 블록 100pcs", "완구/취미", "취미·도서", 19900, 26000, 23, [], False),
    ("제주 감귤 5kg 특품", "식품", "식품·생필품", 14900, 18900, 21, ["골드박스"], True),
    ("차량용 무선 핸드폰 거치대", "자동차용품", "생활·주방", 12900, 19900, 35, ["관측최저"], True),
    ("여성 경량 패딩 조끼", "여성패션", "패션·뷰티", 24900, 39000, 36, [], False),
    ("미니 가습기 500ml 무드등", "가전디지털", "가전·디지털", 13900, 22000, 37, [], True),
    ("유기농 현미 4kg", "식품", "식품·생필품", 17900, 21000, 15, [], True),
    ("운동화 남녀공용 러닝화", "스포츠/레저", "스포츠·레저", 32900, 49000, 33, [], True),
    ("욕실 수납 선반 2단", "생활용품", "생활·주방", 11900, 15900, 25, [], True),
    ("사무용 볼펜 0.5mm 12자루", "문구/오피스", "취미·도서", 4900, 7000, 30, [], False),
    ("반려견 사료 연어 3kg", "반려동물용품", "생활·주방", 25900, 33000, 21, [], True),
    ("아동 상하복 세트 봄가을", "유아동패션", "출산·유아", 15900, 22000, 27, [], False),
    ("에어프라이어 5.5L 대용량", "가전디지털", "가전·디지털", 59900, 89900, 33, ["골드박스"], True),
    ("국내산 오이 10입", "식품", "식품·생필품", 5900, 7900, 25, [], True),
]


def mock_doc() -> dict:
    """키 없이 UI·스키마를 점검할 샘플 문서. 실제 상품 데이터가 아니다."""
    started = time.time()
    rng = random.Random(20261210)
    items = []
    for idx, (name, cat, group, price, original, disc, badges, rocket) in enumerate(SAMPLE_ITEMS):
        pid = f"9{idx:08d}"
        items.append({
            "id": pid,
            "name": name,
            "price": price,
            "originalPrice": original,
            "discount": disc,
            "image": "",
            "category": cat,
            "group": group,
            "badges": badges,
            "rocket": rocket,
            "freeShipping": bool(rocket and rng.random() > 0.4),
            "source": "goldbox" if "골드박스" in badges else ("coupangPL" if "쿠팡PL" in badges else "best"),
            "rank": idx + 1,
            "url": "",
            "sample": True,
            "lowestObserved": "관측최저" in badges,
        })
    doc = build_doc(items, mode="sample", api_calls=0,
                    warnings=[], started=started)
    return doc


# --------------------------------------------------------------------- selftest
def selftest() -> int:
    """네트워크 없이 정규화·병합·가격이력·딥링크 응답 파싱을 점검한다."""
    log("셀프테스트 시작")
    items: dict[str, dict] = {}
    merge_items(items, {"productId": 111, "productName": "테스트 상품 A", "productPrice": 10000,
                        "productImage": "//image.coupangcdn.com/a.jpg", "categoryName": "식품",
                        "isRocket": True}, "goldbox", 1)
    merge_items(items, {"productId": "111", "productName": "테스트 상품 A", "productPrice": 9000,
                        "productImage": "", "categoryName": "식품"}, "best", 3, 1012)
    merge_items(items, {"productId": "112", "productName": "테스트 상품 B", "productPrice": 0}, "best", 1)
    assert list(items) == ["111"], f"병합 실패: {list(items)}"
    assert items["111"]["image"].startswith("https://"), "이미지 보정 실패"
    assert items["111"]["badges"] == ["골드박스"], "배지 병합 실패"

    cache = {"prices": {}}
    for price in (12000, 11000, 9000):
        items["111"]["price"] = price
        update_prices(cache, items)
        time.sleep(0)
    apply_price_signals(items["111"], cache["prices"])
    assert items["111"]["originalPrice"] == 12000, items["111"]["originalPrice"]
    assert items["111"]["discount"] == 25, items["111"]["discount"]
    assert "관측최저" in items["111"]["badges"], items["111"]["badges"]

    assert pid_of("https://www.coupang.com/vp/products/123456?x=1") == "123456"
    assert pid_of("https://www.coupang.com/vp/products/123456/") == "123456"

    fake = CoupangAPI("a", "b", budget=5)
    fake._deeplink_batch = lambda path, pairs, depth=0: {p: f"https://link.coupang.com/a/{p}" for p, _ in pairs}  # type: ignore
    assert fake.deeplink([("111", "")]) == {"111": "https://link.coupang.com/a/111"}, "딥링크 배치 파싱 실패"
    items["111"]["url"] = "https://link.coupang.com/a/111"
    doc = build_doc(list(items.values()), mode="live", api_calls=3, warnings=[], started=time.time())
    errs = validate_doc(doc)
    assert not errs, errs

    # ---- featured 함침: 상대경로 이미지·중복 가격 갱신·재계산·맨 앞 정렬
    featured = normalize_featured([
        {"id": "f-a", "name": "큐레이션 상품 A", "price": 10000, "originalPrice": 30000, "discount": 67,
         "image": "./assets/featured/a.jpg", "group": "생활·주방", "url": "https://link.coupang.com/a/a",
         "featured": True, "featuredRank": 1, "asOf": "2026-12-13"},
        {"id": "f-b", "name": "큐레이션 상품 B", "price": 5000, "originalPrice": 12000, "discount": 58,
         "image": "https://thumbnail.coupangcdn.com/b.jpg", "group": "기타", "url": "https://link.coupang.com/a/b",
         "featured": True, "featuredRank": 2, "asOf": "2026-12-13"},
        {"id": "f-bad", "name": "링크 없는 상품", "price": 1000, "url": ""},          # 링크가 없으면 제외
    ])
    assert len(featured) == 2, f"큐레이션 정규화 실패: {len(featured)}"
    assert featured[0]["image"] == "https://seosan-info.github.io/hotdeal/assets/featured/a.jpg", featured[0]["image"]

    live = [
        # 같은 URL — 실시간 가격(12,000)으로 덮어쓰고 정가 30,000 대비 60% 로 재계산
        {"id": "900", "name": "타사 표기 상품 A", "price": 12000, "originalPrice": 0, "discount": 0,
         "image": "https://whatever/900.jpg", "group": "생활·주방", "badges": ["골드박스"], "rocket": True,
         "source": "goldbox", "rank": 1, "url": "https://link.coupang.com/a/a/"},
        # 같은 상품명(공백·기호 무시) — 실시간 가격이 정가보다 비싸면 할인 표시 제거
        {"id": "901", "name": "큐레이션상품 B", "price": 13000, "originalPrice": 0, "discount": 0,
         "image": "", "group": "기타", "badges": [], "rocket": False, "source": "best", "rank": 2,
         "url": "https://link.coupang.com/a/other"},
        {"id": "902", "name": "일반 실시간 상품", "price": 9000, "originalPrice": 0, "discount": 0,
         "image": "https://whatever/902.jpg", "group": "식품·생필품", "badges": [], "rocket": False,
         "source": "best", "rank": 3, "url": "https://link.coupang.com/a/902"},
    ]
    merged, stats = merge_featured(featured, live, as_of="2026-12-13")
    assert stats == {"featured": 2, "priceUpdated": 2, "duplicatesRemoved": 2}, stats
    assert len(merged) == 3 and merged[0]["id"] == "f-a" and merged[1]["id"] == "f-b", [m["id"] for m in merged]
    a, b = merged[0], merged[1]
    assert a["price"] == 12000 and a["discount"] == 60, (a["price"], a["discount"])
    assert a["originalPrice"] == 30000 and a["asOf"] == "2026-12-13" and a["priceSource"] == "live-api", a
    assert a["rocket"] is True and "골드박스" in a["badges"], a            # 배지·로켓은 큐레이션 카드로
    assert b["price"] == 13000 and b["discount"] == 0 and b["originalPrice"] == 0, b
    assert merged[2]["id"] == "902" and not merged[2].get("featured"), merged[2]

    # 문서 전체 함침: counts·groups 를 함친 결과로 다시 세고 featured 가 맨 앞에 온다
    base = build_doc([
        {"id": "1", "name": "가장 비싼 실시간", "price": 200000, "originalPrice": 0, "discount": 0, "image": "https://x/1.jpg",
         "group": "가전·디지털", "badges": [], "rocket": True, "source": "best", "rank": 1, "url": "https://link.coupang.com/a/1"},
    ], mode="live", api_calls=0, warnings=[], started=time.time())
    full = merge_featured_doc(base, featured, as_of="2026-12-13")
    assert full["counts"]["total"] == 3 and full["counts"]["featured"] == 2, full["counts"]
    assert sum(full["groups"].values()) == 3, full["groups"]
    assert not validate_doc(full), validate_doc(full)

    # 이미 함침된 문서를 다시 함치면: 중복이 늘지 않고, 실시간 가격·배지는 이어받는다
    again = merge_featured_doc(full, normalize_featured([
        {"id": "f-a", "name": "큐레이션 상품 A", "price": 10000, "originalPrice": 30000, "discount": 67,
         "image": "./assets/featured/a.jpg", "group": "생활·주방", "url": "https://link.coupang.com/a/a",
         "featured": True, "featuredRank": 1},
        {"id": "f-b", "name": "큐레이션 상품 B", "price": 5000, "originalPrice": 12000, "discount": 58,
         "image": "https://thumbnail.coupangcdn.com/b.jpg", "group": "기타", "url": "https://link.coupang.com/a/b",
         "featured": True, "featuredRank": 2},
    ]), as_of="2026-12-14")
    again_a, again_b = again["items"][0], again["items"][1]
    assert again["counts"]["total"] == 3 and again["featured"]["carriedFromPrevious"] == 2, again["featured"]
    assert again_a["price"] == 12000 and again_a["discount"] == 60 and "골드박스" in again_a["badges"], again_a
    assert again_a["asOf"] == "2026-12-13", again_a["asOf"]      # 이어받은 가격의 확인 날짜 유지
    assert again_b["price"] == 13000 and again_b["discount"] == 0, again_b

    # ---- 맨 위 12칸: 할인율 20% 미만 best·골드박스는 상단에서 빠지고, 모자라면 큐레이션으로 채운다
    def _mk(iid, name, disc, price, source, featured=False, frank=999):
        return {"id": iid, "name": name, "price": price,
                "originalPrice": int(price / (1 - disc / 100)) if disc else 0,
                "discount": disc, "image": "https://x/%s.jpg" % iid, "category": "식품",
                "group": "식품·생필품", "badges": ["골드박스"] if source == "goldbox" else [],
                "rocket": True, "freeShipping": True, "source": source, "rank": 1,
                "url": "https://link.coupang.com/a/%s" % iid,
                "featured": featured, "featuredRank": frank}

    brands_top = ["가나", "다라", "마바", "사아", "자차", "카타", "파하", "거너",
                  "더러", "머버", "서어", "저저", "처처", "커커"]
    top_pool = [
        _mk("b-low1", "서울우유 요거트", 4, 7180, "best"),       # 저할인 best — 상단 제외
        _mk("b-low2", "곰곰 구운란", 0, 10700, "best"),          # 정가 정보 없음 — 상단 제외
        _mk("g-low", "폴딩 수납박스", 1, 18800, "goldbox"),      # 저할인 골드박스 — 상단 제외
        _mk("b-hot", "국내산 백오이", 43, 3980, "best"),         # 진짜 핫딜 — 상단 유지
        _mk("g-mid", "알뜰 세탁세제 리필", 25, 12900, "goldbox"),  # 20% 이상 골드박스 — 상단 유지
    ] + [_mk("f-t%02d" % n, "%s 상품" % b, disc, 9000 + n * 100, "best", featured=True, frank=n)
         for n, (b, disc) in enumerate(zip(brands_top, [70, 68, 66, 64, 62, 60, 58, 56, 54, 52,
                                                        50, 48, 46, 44]), 1)]
    top_doc = compose_top(top_pool)
    top_ids = [i["id"] for i in top_doc if i.get("top")]
    assert len(top_ids) == TOP_SLOTS, (len(top_ids), top_ids)
    assert [int(i["topRank"]) for i in top_doc if i.get("top")] == list(range(1, TOP_SLOTS + 1)), top_ids
    assert all(int(i["discount"]) >= DAILY_MIN_DISCOUNT for i in top_doc if i.get("top")), \
        [(i["id"], i["discount"]) for i in top_doc if i.get("top")]
    for low_id in ("b-low1", "b-low2", "g-low"):
        assert low_id not in top_ids, (low_id, top_ids)
    assert "b-hot" in top_ids and "g-mid" in top_ids, top_ids
    log("셀프테스트 통과")
    return 0


# ------------------------------------------------------------------------ main
def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="쿠팡 파트너스 오픈 API 핫딜 데이터 생성")
    p.add_argument("--mock", action="store_true", help="API 키 없이 샘플 데이터 생성")
    p.add_argument("--dry-run", action="store_true", help="수집·검증만 하고 파일을 쓰지 않음")
    p.add_argument("--selftest", action="store_true", help="네트워크 없이 자체 점검")
    p.add_argument("--out", default=str(DEALS_PATH), help="출력 JSON 경로 (기본 deals.json)")
    p.add_argument("--limit", type=int, default=120, help="내보낼 상품 수 상한")
    p.add_argument("--max-calls", type=int, default=8, help="실행당 API 호출 예산(기본 8회)")
    p.add_argument("--categories", default="", help="베스트 카테고리 ID 목록(쉼표). 기본 %s"
                   % ",".join(map(str, DEFAULT_CATEGORIES)))
    p.add_argument("--with-coupangpl", action="store_true",
                   help="쿠팡PL 수집 포함(기본은 호출 수를 줄이기 위해 생략)")
    p.add_argument("--no-coupangpl", action="store_true", help="(옛 옵션·무시됨) 쿠팡PL 생략이 기본")
    p.add_argument("--no-links", action="store_true", help="딥링크 변환 생략(구조 점검용)")
    p.add_argument("--no-featured", action="store_true",
                   help="featured.json 병합 생략(기본은 같은 디렉터리의 featured.json 을 맨 앞에 합침)")
    p.add_argument("--merge-featured-only", action="store_true",
                   help="API 호출 없이 기존 deals.json + featured.json 만 합쳐 다시 쓴다(호출 0회)")
    p.add_argument("--update-sitemap", action="store_true", help="sitemap.xml lastmod 갱신")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()

    started = time.time()
    out_path = pathlib.Path(args.out)

    # ── API 호출 없이 기존 deals.json 에 featured.json 만 함치는 모드 ──
    if args.merge_featured_only:
        prev = read_json(out_path, None)
        if not prev or not prev.get("items"):
            log(f"{out_path.name} 이 없어 함칠 실시간 목록이 없습니다(먼저 수집을 돌려야 합니다).")
            return 1
        feats = load_featured_items()
        if not feats:
            log("featured.json 이 없거나 쓸 수 있는 항목이 없어 그대로 둡니다.")
            return 2
        now = now_kst()
        doc = merge_featured_doc(prev, feats, as_of=now.strftime("%Y-%m-%d"))
        doc["mergedAt"] = now.isoformat(timespec="seconds")
        doc["updatedAt"] = doc["mergedAt"]
        doc["updatedLabel"] = f"{now.year}년 {now.month:02d}월 {now.day:02d}일 {now:%H:%M}"
        errs = validate_doc(doc)
        if errs:
            for e in errs:
                log(f"  스키마 오류: {e}")
            return 1
        info = doc.get("featured") or {}
        log(f"함침 완료(API 호출 0회): 총 {doc['counts']['total']}개 = 큐레이션 {info.get('count')} + "
            f"실시간 {doc['counts']['total'] - (info.get('count') or 0)} · 중복 제거 "
            f"{info.get('duplicatesRemoved')}건(가격 갱신 {info.get('priceUpdated')}건)")
        if args.dry_run:
            log("dry-run: 파일 미기록")
            return 0
        write_json(out_path, doc)
        log(f"→ {out_path}")
        return 0

    cache = read_json(CACHE_PATH, {})
    cache.setdefault("links", {})
    cache.setdefault("prices", {})
    cache.setdefault("api", {})

    if args.mock:
        doc = mock_doc()
        errs = validate_doc(doc)
        if errs:
            for e in errs:
                log(f"  스키마 오류: {e}")
            return 1
        write_json(out_path, doc)
        log(f"샘플 데이터 {doc['counts']['total']}개 → {out_path}")
        return 0

    access = os.environ.get("COUPANG_PARTNERS_ACCESS_KEY", "").strip()
    secret = os.environ.get("COUPANG_PARTNERS_SECRET_KEY", "").strip()
    if not access or not secret:
        log("환경변수 COUPANG_PARTNERS_ACCESS_KEY / COUPANG_PARTNERS_SECRET_KEY 가 없습니다.")
        log("  · GitHub Actions: 저장소 Settings → Secrets and variables → Actions 에 두 값을 등록하세요.")
        log("  · 로컬 UI 점검만 하려면: python update_deals.py --mock")
        return 3

    api = CoupangAPI(access, secret, budget=args.max_calls,
                     sub_id=os.environ.get("COUPANG_SUB_ID", ""))
    if cache["api"].get("productPath"):
        api._product_tpl = cache["api"]["productPath"]
    if cache["api"].get("deeplinkPath"):
        api._deeplink_tpl = cache["api"]["deeplinkPath"]

    items: dict[str, dict] = {}
    warnings: list[str] = []
    failures: list[str] = []

    def safe(label: str, fn):
        try:
            return fn()
        except AuthError:
            raise
        except RateLimited:
            raise
        except BudgetExceeded:
            warnings.append(f"{label}: 호출 예산 소진으로 생략")
            return None
        except ApiError as exc:
            failures.append(f"{label}: {exc}")
            log(f"  {label} 실패 — {exc}")
            return None

    log("골드박스 수집")
    gold = safe("골드박스", api.goldbox)
    if gold:
        log(f"  상품 응답 필드: {sorted(gold[0].keys())}")
    for rank, prod in enumerate(gold or [], 1):
        merge_items(items, prod, "goldbox", rank)
    log(f"  골드박스 {len(gold or [])}개")

    if args.with_coupangpl:
        log("쿠팡PL 수집")
        pl = safe("쿠팡PL", api.coupang_pl)
        for rank, prod in enumerate(pl or [], 1):
            merge_items(items, prod, "coupangPL", rank)
        log(f"  쿠팡PL {len(pl or [])}개")

    cats = [int(c) for c in (args.categories or "").split(",") if c.strip().isdigit()] \
        or DEFAULT_CATEGORIES
    log(f"카테고리 베스트 수집 ({len(cats)}곳)")
    for cid in cats:
        try:
            rows = api.best(cid)
        except (AuthError, RateLimited):
            raise
        except BudgetExceeded:
            warnings.append("카테고리 베스트: 호출 예산 소진")
            break
        except ApiError as exc:
            failures.append(f"베스트 {cid}: {exc}")
            log(f"  베스트 {cid} 실패 — {exc}")
            continue
        for rank, prod in enumerate(rows, 1):
            merge_items(items, prod, "best", rank, cid)
        log(f"  베스트 {cid}: {len(rows)}개")
        time.sleep(0.15)

    log(f"수집 상품 {len(items)}개 (API {api.calls}회)")

    update_prices(cache, items)
    for item in items.values():
        apply_price_signals(item, cache["prices"])

    # 딥링크
    if args.no_links or args.dry_run:
        missing = [pid for pid in items if pid not in cache["links"]]
        warnings.append(f"딥링크 변환 생략 — {len(missing)}건이 링크 없음 상태로 남음")
        log(f"딥링크 변환 생략({len(missing)}건 필요)")
    else:
        ts = int(time.time())
        # 이미 변환된 링크 재사용 — cache.json + 직전 deals.json 의 url 은 다시 요청하지 않는다.
        prev_doc = read_json(out_path, None) or {}
        reused = 0
        for old in prev_doc.get("items") or []:
            if old.get("featured"):
                continue                  # 큐레이션 항목은 API 상품이 아니므로 링크 캐시에 넣지 않는다
            opid = str(old.get("id") or "").strip()
            ourl = str(old.get("url") or "").strip()
            if opid and "link.coupang.com" in ourl and opid not in cache["links"]:
                cache["links"][opid] = {"url": ourl, "ts": ts}
                reused += 1
        expired = [pid for pid, rec in cache["links"].items()
                   if ts - int(rec.get("ts") or 0) > LINK_TTL]
        for pid in expired:
            cache["links"].pop(pid, None)
        pending = [pid for pid in items if pid not in cache["links"]]
        reused_total = len(items) - len(pending)
        # 한도 보호: 실행당 50개만, 노출 우선순위(수요 높은 품목) 순으로 1배치
        pending.sort(key=lambda p: (-demand_score(items[p]),
                                    -int(items[p].get("discount") or 0),
                                    int(items[p].get("rank") or 99)))
        need_pairs = [(pid, items[pid].get("productUrl") or "") for pid in pending[:MAX_LINK_ITEMS]]
        if len(pending) > len(need_pairs):
            log(f"  이번 실행 변환 상한 {MAX_LINK_ITEMS}개 — {len(pending) - len(need_pairs)}건은 다음 실행에서 변환")
        log(f"딥링크 재사용 {reused_total}건(직전 deals.json {reused}건) · 변환 대상 {len(need_pairs)}건 "
            f"(미변환 대기 {len(pending) - len(need_pairs)}건)")
        need = need_pairs
        made: dict[str, str] = {}
        try:
            made = api.deeplink(need)
        except RateLimited:
            raise
        except BudgetExceeded:
            warnings.append("딥링크: 호출 예산 소진 — 일부 상품 링크 없음")
        except ApiError as exc:
            failures.append(f"딥링크: {exc}")
            log(f"  딥링크 실패 — {exc}")
        for pid, url in made.items():
            cache["links"][pid] = {"url": url, "ts": ts}
        log(f"  변환 성공 {len(made)}/{len(need)}건")

    for pid, item in items.items():
        item["url"] = (cache["links"].get(pid) or {}).get("url", "")
        item.pop("productUrl", None)   # 내부용 필드는 공개 데이터에 남기지 않는다

    final = [i for i in items.values() if i["url"] or args.no_links]
    if len(final) > args.limit:
        final.sort(key=rank_key)
        final = final[:args.limit]

    doc = build_doc(final, mode="live", api_calls=api.calls, warnings=warnings, started=started)
    doc["api"] = {
        "productPath": api._product_tpl,
        "deeplinkPath": api._deeplink_tpl,
        "failures": failures[:10],
    }
    # 고할인 큐레이션(featured.json)을 맨 앞에 함침 — API 호출 0회 추가
    if not args.no_featured:
        feats = load_featured_items()
        if feats:
            doc = merge_featured_doc(doc, feats, as_of=now_kst().strftime("%Y-%m-%d"))
            info = doc["featured"]
            log(f"  큐레이션 함침: {info['count']}종 맨 앞 · 중복 제거 {info['duplicatesRemoved']}건"
                f"(가격 갱신 {info['priceUpdated']}건) · API 호출 0회 추가")
        else:
            log("  featured.json 없음 — 실시간 목록만 기록")
    errs = validate_doc(doc)
    if errs:
        for e in errs:
            log(f"  스키마 오류: {e}")
        return 1

    if args.dry_run:
        log(f"dry-run: {len(final)}개 · 스키마 통과 · 파일 미기록")
        if final:
            log(f"  예: {final[0]['name'][:40]} {final[0]['price']:,}원 ({final[0]['group']})")
        return 0

    # 직전 데이터 보호: 결과가 너무 적으면 덮어쓰지 않는다
    prev = read_json(out_path, None)
    if len(final) < MIN_ITEMS:
        log(f"결과가 {len(final)}개로 적어 {out_path.name} 을 덮어쓰지 않습니다.")
        if failures:
            log("  실패: " + " / ".join(failures[:3]))
        return 2

    write_json(out_path, doc)
    cache["api"]["productPath"] = api._product_tpl
    cache["api"]["deeplinkPath"] = api._deeplink_tpl
    prune_cache(cache)
    write_json(CACHE_PATH, cache)

    if args.update_sitemap and SITEMAP_PATH.exists():
        today = now_kst().strftime("%Y-%m-%d")
        text = SITEMAP_PATH.read_text("utf-8")
        text = re.sub(r"<lastmod>[^<]*</lastmod>", f"<lastmod>{today}</lastmod>", text, count=1)
        SITEMAP_PATH.write_text(text, "utf-8")

    prev_total = (prev or {}).get("counts", {}).get("total")
    log(f"완료: {len(final)}개 → {out_path} (직전 {prev_total})")
    log(f"  골드박스 {doc['counts']['goldbox']} / 쿠팡PL {doc['counts']['coupangPL']} / "
        f"베스트 {doc['counts']['best']} / 관측최저 {doc['counts']['bestPrice']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AuthError as exc:
        log(f"{exc}")
        log("  · partners.coupang.com → 추가기능 → 파트너스 API 에서 키를 다시 확인하고,")
        log("    GitHub Secrets 의 이름(COUPANG_PARTNERS_ACCESS_KEY / _SECRET_KEY)과 값을 맞춰 주세요.")
        sys.exit(5)
    except LimitHit as exc:
        log(f"호출 한도/차단을 만나 즉시 중단했습니다({exc})")
        log(f"  · 재시도·다른 경로 시도·다음 엔드포인트 호출 없이 멈췄고, "
            f"{DEALS_PATH.name}·{CACHE_PATH.name} 은 수정하지 않았습니다.")
        sys.exit(4)
    except ApiError as exc:
        log(f"API 오류로 중단했습니다: {exc}")
        sys.exit(4)
    except KeyboardInterrupt:
        sys.exit(130)
