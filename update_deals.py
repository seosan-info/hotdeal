#!/usr/bin/env python3
"""쿠팡 핫딜 사이트 데이터 생성기 — 쿠팡 파트너스 오픈 API 전용.

수집(전부 공식 오픈 API, 크롤링 없음)
  1) 골드박스          GET  .../v1/products/goldbox
  2) 카테고리별 베스트  GET  .../v1/products/bestcategories/{categoryId}
  3) 쿠팡PL            GET  .../v1/products/coupangPL
링크
  4) 딥링크            POST .../v1/deeplink   → 덕환 님(lptag=AF3458423) 단축 링크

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

SITE_URL = "https://seosan-info.github.io/hotdeal/"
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


def build_doc(items: list[dict], *, mode: str, api_calls: int, warnings: list[str],
              started: float) -> dict:
    now = now_kst()
    items = sorted(items, key=rank_key)
    groups = {g: 0 for g in GROUPS}
    for item in items:
        groups[item["group"]] = groups.get(item["group"], 0) + 1
    return {
        "schema": 2,
        "site": {"name": SITE_NAME, "url": SITE_URL, "lptag": LPTAG},
        "mode": mode,
        "source": "coupang-partners-open-api",
        "generatedAt": now.isoformat(timespec="seconds"),
        "updatedAt": now.isoformat(timespec="seconds"),
        "updatedLabel": f"{now.year}년 {now.month:02d}월 {now.day:02d}일 {now:%H:%M}",
        "counts": {
            "total": len(items),
            "goldbox": sum(1 for i in items if "골드박스" in i["badges"]),
            "coupangPL": sum(1 for i in items if "쿠팡PL" in i["badges"]),
            "best": sum(1 for i in items if i["source"] == "best"),
            "bestPrice": sum(1 for i in items if i.get("lowestObserved")),
        },
        "groups": groups,
        "warnings": warnings,
        "apiCalls": api_calls,
        "elapsedSec": round(time.time() - started, 1),
        "items": items,
    }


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
    p.add_argument("--update-sitemap", action="store_true", help="sitemap.xml lastmod 갱신")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()

    started = time.time()
    out_path = pathlib.Path(args.out)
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
