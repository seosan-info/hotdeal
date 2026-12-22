#!/usr/bin/env python3
"""hotdeal-v2 검증 — 폴센트 스타일 개편본.

확인
  · 콘솔/페이지 오류 0, 실패 요청 0, 이미지 로드 실패 0, 가로 넘침 0
  · featured.json + deals.json 병합(중복 제거) 및 큐레이션 우선 정렬
  · 상단 배너 통계 = 실제 카운트, TOP 레일 10장
  · 필터(초특급/역대급최저/로켓배송/골드박스/카테고리), 검색, 정렬, 초기화
  · 10% 미만 할인 배지 숨김
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import pathlib
import socketserver
import sys
import threading
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent
if not (ROOT / "index.html").exists():
    ROOT = ROOT.parent
SHOTS = ROOT / "shots"
PORT = 8412
failures: list[str] = []
# 샌드박스처럼 브라우저가 바깥 네트워크로 나가면 죽는 환경용 옵션.
# 켜면 상품 이미지 같은 외부 요청을 파이톤이 대신 받아 페이지에 넣어 준다(검증하는 이미지 바이트는 동일).
PROXY_REMOTE = os.environ.get("HOTDEAL_VERIFY_PROXY") == "1"
_PROXY_CACHE: dict[str, tuple[int, str, bytes]] = {}


def proxy_route(route):
    url = route.request.url
    if url.startswith(f"http://127.0.0.1:{PORT}") or url.startswith("data:"):
        route.continue_()
        return
    if url not in _PROXY_CACHE:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hotdeal-verify/2.0"})
            with urllib.request.urlopen(req, timeout=20) as res:
                _PROXY_CACHE[url] = (res.status, res.headers.get_content_type(), res.read())
        except Exception as exc:                      # 404·타임아웃 등은 그대로 실패로 남긴다
            _PROXY_CACHE[url] = (0, "", str(exc).encode())
    status, ctype, body = _PROXY_CACHE[url]
    if status:
        route.fulfill(status=status, content_type=ctype or "application/octet-stream", body=body)
    else:
        route.abort()


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def check(cond, msg):
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if not cond:
        failures.append(msg)


def overflow(page):
    return page.evaluate("() => Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth)")


def img_failures(page):
    return page.evaluate("""() => Array.from(document.images)
        .filter(i => i.complete && i.naturalWidth === 0)
        .map(i => i.currentSrc || i.src)""")


def main() -> int:
    SHOTS.mkdir(exist_ok=True)
    deals = json.loads((ROOT / "deals.json").read_text("utf-8"))
    feat = json.loads((ROOT / "featured.json").read_text("utf-8"))
    n_feat = len(feat["items"])
    httpd = serve()
    browser = None
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for name, size in (("mobile", (390, 844)), ("desktop", (1280, 800))):
                print(f"\n[{name} {size[0]}x{size[1]}]")
                ctx = browser.new_context(viewport={"width": size[0], "height": size[1]},
                                          device_scale_factor=1, is_mobile=size[0] < 700,
                                          has_touch=size[0] < 700, locale="ko-KR")
                page = ctx.new_page()
                errors, failed = [], []
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("requestfailed", lambda r: failed.append(r.url))
                if PROXY_REMOTE:
                    page.route("**/*", proxy_route)
                page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="networkidle")
                page.wait_for_selector(".card", timeout=10000)
                page.wait_for_timeout(700)

                page.screenshot(path=str(SHOTS / f"{name}-top.png"))
                check(not errors, f"콘솔·페이지 오류 0 ({errors[:2]})")
                check(not failed, f"실패 요청 0 ({failed[:2]})")
                check(overflow(page) == 0, f"가로 넘침 0px (넘침 {overflow(page)}px)")
                imgs = img_failures(page)
                check(not imgs, f"이미지 로드 실패 0건 ({imgs[:2]})")

                all_total = int(page.locator("#filterChips .chip").nth(0).inner_text().split("\n")[-1].replace(",", ""))
                n_feat_card = page.evaluate("() => document.querySelectorAll('.card.is-feat').length")
                check(all_total == len(deals["items"]),
                      f"병합 상품 {all_total}개 = deals.json {len(deals['items'])}개 (featured.json 재추가 중복 없음)")
                check(n_feat_card == n_feat,
                      f"큐레이션 카드 {n_feat_card}장 = featured.json {n_feat}종 (중복 카드 0)")
                asof = page.evaluate("""() => {
                    const tags=[...document.querySelectorAll('.card .tag.confirm')];
                    return {n:tags.length, sample:tags.slice(0,2).map(t=>t.textContent),
                            inFeat:tags.every(t=>t.closest('.card').classList.contains('is-feat'))};
                }""")
                check(asof["n"] == n_feat and all("확인가" in s for s in asof["sample"]),
                      f"'확인가' 날짜 라벨 {asof['n']}장 ({asof['sample']})")
                check(asof["inFeat"], "'확인가' 라벨은 큐레이션 카드에만")
                label_over = page.evaluate("""() => [...document.querySelectorAll('.card .tag.confirm')]
                    .reduce((m,t)=>Math.max(m, Math.ceil(t.getBoundingClientRect().width)), 0)""")
                check(label_over < 120, f"'확인가' 라벨 폭 {label_over}px (한 줄 유지)")

                # 배너 통계
                stats = page.evaluate("""() => ({
                    hot: +document.getElementById('statHot').textContent,
                    low: +document.getElementById('statLow').textContent,
                    gold: +document.getElementById('statGold').textContent,
                    banner: document.querySelector('.banner h2').textContent,
                    rail: document.querySelectorAll('.rail .mini').length,
                    railHidden: document.getElementById('railSec').hidden
                })""")
                check(stats["hot"] >= 20, f"배너 초특급 {stats['hot']}개")
                check(stats["low"] >= 3, f"배너 역대급최저 {stats['low']}개")
                check(stats["banner"].find("20% 이상 초특급") >= 0, f"배너 문구 '{stats['banner']}'")
                check(4 <= stats["rail"] <= 10 and not stats["railHidden"], f"급하락 레일 {stats['rail']}장(상단 생활용품 고할인)")

                # 기본 정렬: 맨 위 12칸 = deals.json topRank 순서(실수요 생활용품, KST 날짜 시드 일일 회전)
                top_items = sorted((i for i in deals["items"] if i.get("top")), key=lambda i: i["topRank"])
                first_ids = page.eval_on_selector_all(".card", "els => els.slice(0,12).map(e => e.dataset.id)")
                check(len(top_items) == 12 and first_ids == [i["id"] for i in top_items],
                      f"상단 12장 = deals.json topRank 순서 (topDay {deals.get('topDay')}, {first_ids[:2]}…)")
                bad_top = [i["name"] for i in top_items
                           if i["discount"] < 20
                           and not (i["discount"] == 0 and not i.get("featured") and i.get("source") in ("goldbox", "best"))]
                check(not bad_top, f"상단 할인 기준(확인된 할인은 20%↑ · 실시간 0% 미상 허용) {bad_top[:2]}")

                # 10% 미만 배지 숨김 (더 보기로 전체를 펼친 뒤 확인)
                while not page.locator("#more").is_hidden():
                    page.locator("#moreBtn").click()
                    page.wait_for_timeout(200)
                low_off = page.evaluate("""() => {
                    const cards=[...document.querySelectorAll('.card')].filter(c=>+c.dataset.discount<10);
                    return {n:cards.length, bad:cards.filter(c=>c.querySelector('.rate')||c.querySelector('.disc')).length,
                            sample: cards.slice(0,3).map(c=>c.dataset.discount)};
                }""")
                check(low_off["n"] > 0 and low_off["bad"] == 0,
                      f"10% 미만 카드 {low_off['n']}장 할인 배지 숨김 (샘플 {low_off['sample']})")
                check(overflow(page) == 0, "전체 펼침 후 가로 넘침 0")
                if page.locator("#reset").is_visible():
                    page.locator("#reset").click(); page.wait_for_timeout(250)

                def count_after(selector_fn):
                    selector_fn()
                    page.wait_for_timeout(250)
                    return int(page.locator("#countLine b").first.inner_text().replace(",", ""))

                n_hot = count_after(lambda: page.locator("#filterChips .chip").nth(1).click())
                check(n_hot == stats["hot"], f"초특급 필터 {n_hot}개 = 배너 {stats['hot']}")
                n_low = count_after(lambda: page.locator("#filterChips .chip").nth(2).click())
                check(n_low >= 3, f"역대급최저 필터(초특급 AND) {n_low}개")
                page.locator("#reset").click(); page.wait_for_timeout(200)
                n_rocket = count_after(lambda: page.locator("#filterChips .chip").nth(3).click())
                check(n_rocket > 0, f"로켓배송 필터 {n_rocket}개")
                page.locator("#reset").click(); page.wait_for_timeout(200)
                n_gold = count_after(lambda: page.locator("#filterChips .chip").nth(4).click())
                check(n_gold == stats["gold"], f"골드박스 필터 {n_gold}개 = 배너 {stats['gold']}")
                check(overflow(page) == 0, "필터 후 가로 넘침 0")
                page.locator("#reset").click(); page.wait_for_timeout(200)

                # 검색
                page.fill("#q", "세제"); page.wait_for_timeout(400)
                n_q = int(page.locator("#countLine b").first.inner_text().replace(",", ""))
                check(n_q >= 2, f"검색 '세제' {n_q}개")
                page.locator("#clear").click(); page.wait_for_timeout(300)

                # 정렬
                page.select_option("#sort", "low"); page.wait_for_timeout(250)
                prices = page.eval_on_selector_all(".card", "els => els.map(e => +e.dataset.price)")
                check(prices == sorted(prices), f"낮은가격 정렬 ({prices[:4]}…)")
                page.select_option("#sort", "rec"); page.wait_for_timeout(250)

                # 링크
                hrefs = page.eval_on_selector_all(".card a, .rail a", "els => els.map(e => e.href)")
                check(all(h.startswith("https://") for h in hrefs), "카드·레일 링크 전부 https")
                check(any("link.coupang.com" in h for h in hrefs), "단축 링크 사용 확인")

                # 대가성 문구 고정
                page.evaluate("window.scrollTo(0, 1600)")
                page.wait_for_timeout(300)
                top = page.evaluate("() => document.getElementById('disclosure').getBoundingClientRect().top")
                check(abs(top) < 1, f"대가성 문구 스크롤 후 상단 고정 (top={top:.1f})")
                tbd = page.evaluate("""() => {
                    const d=document.getElementById('disclosure').getBoundingClientRect();
                    const t=document.getElementById('toolbar').getBoundingClientRect();
                    return {d:d.bottom, t:t.top};
                }""")
                check(tbd["t"] >= tbd["d"] - 0.6, f"툴바가 문구 아래 붙음 ({tbd['d']:.1f} / {tbd['t']:.1f})")
                check(overflow(page) == 0, "스크롤 후 가로 넘침 0")

                page.screenshot(path=str(SHOTS / f"{name}-list.png"))
                page.evaluate("window.scrollTo(0,0)"); page.wait_for_timeout(200)
                page.screenshot(path=str(SHOTS / f"{name}-full.png"), full_page=True)
                ctx.close()

            # 폴백: JSON 둘 다 막았을 때
            print("\n[deals.json·featured.json 차단 → 동봉 폴백]")
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ko-KR")
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.route("**/deals.json", lambda r: r.abort())
            page.route("**/featured.json", lambda r: r.abort())
            page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="domcontentloaded")
            page.wait_for_selector(".card", timeout=6000)
            page.wait_for_timeout(400)
            check(page.locator(".card").count() == 3, f"폴백 카드 {page.locator('.card').count()}장")
            check(not errs, f"폴백 오류 0 ({errs[:2]})")
            check(overflow(page) == 0, "폴백 가로 넘침 0")
            page.screenshot(path=str(SHOTS / "fallback.png"))
            ctx.close()

            # 320px
            print("\n[320px]")
            ctx = browser.new_context(viewport={"width": 320, "height": 640}, locale="ko-KR")
            page = ctx.new_page()
            if PROXY_REMOTE:
                page.route("**/*", proxy_route)
            page.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="networkidle")
            page.wait_for_selector(".card")
            page.wait_for_timeout(400)
            check(overflow(page) == 0, f"320px 가로 넘침 0 ({overflow(page)}px)")
            page.screenshot(path=str(SHOTS / "w320.png"))
            ctx.close()
            browser.close()
    finally:
        httpd.shutdown()

    print("\n" + ("모든 검증 통과" if not failures else f"실패 {len(failures)}건"))
    for f in failures:
        print(" -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
