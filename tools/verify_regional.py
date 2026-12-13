#!/usr/bin/env python3
"""지역 생활정보 사이트(🔥 실시간핫딜 탭)가 이 deals.json 을 읽었을 때의 검증.

지역 사이트는 hotdeal/deals.json 하나만 브라우저에서 직접 fetch 해 카드를 그린다
(예: https://seosan-info.github.io/gyeongju/ 의 renderHotdeal()). 그래서 여기서는
그 페이지를 실제로 받아, 탭을 열고, 카드·이미지·링크가 제대로 뜨는지 본다.

  · 쿠팡 API 호출 0회 (사이트가 받아 둔 JSON 을 읽기만 한다)
  · 이 검증은 브라우저가 바깥 네트워크로 나가면 죽는 샌드박스에서도 돌도록
    외부 요청을 파이톤이 대신 받아 넣는다(받아 오는 이미지 바이트는 실제 파일과 같다).

사용
  python tools/verify_regional.py                        # 기본: 경주 페이지
  python tools/verify_regional.py --site yeosu --show 12
"""
from __future__ import annotations

import argparse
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
TMP = ROOT / ".verify"
PORT = 8413
failures: list[str] = []
_cache: dict[str, tuple[int, str, bytes]] = {}


def fetch(url: str, timeout: int = 25) -> tuple[int, str, bytes]:
    if url in _cache:
        return _cache[url]
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "hotdeal-verify/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as res:
            _cache[url] = (res.status, res.headers.get_content_type(), res.read())
    except Exception as exc:                     # noqa: BLE001 - 상태만 남기고 실패로 처리
        _cache[url] = (0, "", str(exc).encode())
    return _cache[url]


def check(cond, msg):
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if not cond:
        failures.append(msg)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="gyeongju", help="지역 사이트 경로 (기본 gyeongju)")
    ap.add_argument("--show", type=int, default=12, help="탭에 보이는 카드 수 (사이트 HD_SHOW)")
    args = ap.parse_args()

    page_url = f"https://seosan-info.github.io/{args.site}/"
    status, _, body = fetch(page_url)
    if not status:
        print(f"지역 페이지를 받지 못했습니다: {page_url} {body[:120]!r}")
        return 1
    TMP.mkdir(exist_ok=True)
    local_page = TMP / "regional.html"
    local_page.write_bytes(body)

    deals = json.loads((ROOT / "deals.json").read_text("utf-8"))
    items = deals.get("items") or []
    by_name = {str(i.get("name", "")).strip(): i for i in items}
    n_feat = sum(1 for i in items if i.get("featured"))

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def route(r):
        url = r.request.url
        if url.startswith(f"http://127.0.0.1:{PORT}"):
            r.continue_()
        elif url.rstrip("/") == "https://seosan-info.github.io/hotdeal/deals.json":
            r.fulfill(status=200, content_type="application/json",
                      body=(ROOT / "deals.json").read_bytes())
        elif url.startswith("https://seosan-info.github.io/hotdeal/assets/"):
            rel = url.split("/hotdeal/", 1)[1]
            path = ROOT / rel
            if path.exists():
                r.fulfill(status=200, content_type="image/jpeg", body=path.read_bytes())
            else:
                r.abort()
        else:
            # 상품 썸네일(쿠팡 CDN)은 실물 바이트를 받아 넣고, 그 밖의 외부 자원(지도 스크립트 등)은 막는다
            if any(ext in url.lower() for ext in (".jpg", ".jpeg", ".png", ".webp")):
                st, ctype, buf = fetch(url)
                if st:
                    r.fulfill(status=st, content_type=ctype or "image/jpeg", body=buf)
                else:
                    r.abort()
            else:
                r.abort()

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for name, size in (("mobile", (390, 844)), ("desktop", (1280, 800))):
                print(f"\n[지역 사이트 {args.site} · {name} {size[0]}x{size[1]}]")
                ctx = browser.new_context(viewport={"width": size[0], "height": size[1]},
                                          is_mobile=size[0] < 700, has_touch=size[0] < 700,
                                          locale="ko-KR")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.route("**/*", route)
                page.goto(f"http://127.0.0.1:{PORT}/.verify/regional.html", wait_until="load",
                          timeout=60000)
                page.wait_for_timeout(800)
                # 사이트의 실제 핫딜 탭 열기 (기본 탭은 병원 목록)
                page.evaluate("() => { if (typeof selectTier === 'function') selectTier('hotdeal'); }")
                try:
                    page.wait_for_selector(".hd-card", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(1500)

                cards = page.eval_on_selector_all(".hd-card", """els => els.map(e => ({
                    name: (e.querySelector('.hd-name') || {}).textContent || '',
                    href: e.href,
                    img: (e.querySelector('img') || {}).src || '',
                    imgOk: !!e.querySelector('img') && e.querySelector('img').naturalWidth > 0,
                    off: (e.querySelector('.hd-disc') || {}).textContent || ''
                }))""")
                check(len(cards) == args.show, f"카드 {len(cards)}장 (사이트 기대 {args.show}장)")
                names = [c["name"].replace("🔥 ", "").strip() for c in cards]
                matched = [by_name.get(n) for n in names]
                check(all(m is not None for m in matched), f"카드 상품이 deals.json 과 일치 ({names[:2]})")
                check(all(m and m.get("featured") for m in matched),
                      f"상단 카드 전부 큐레이션 {n_feat}종 안 (featured {sum(1 for m in matched if m and m.get('featured'))}/{len(names)})")
                check(all(c["imgOk"] for c in cards),
                      f"이미지 로드 성공 {sum(1 for c in cards if c['imgOk'])}/{len(cards)}장")
                check(all(c["href"].startswith("https://") for c in cards), "카드 링크 전부 https")
                check(all("link.coupang.com" in c["href"] for c in cards), "단축 링크로 이동")
                offs = [int(c["off"].replace("%", "") or 0) for c in cards]
                check(all(o >= 20 for o in offs), f"상단 카드 할인율 20%↑ {offs}")

                count_txt = page.eval_on_selector(".count", "e => e.textContent") if page.locator(".count").count() else ""
                check("실시간핫딜" in count_txt, f"탭 머리글 '{count_txt.strip()[:40]}'")
                shots = ROOT / "shots"
                shots.mkdir(exist_ok=True)
                page.screenshot(path=str(shots / f"regional-{args.site}-{name}.png"))
                ext_errors = [e for e in errors if "ht" in e.lower() or "hd" in e.lower()]
                check(not ext_errors, f"핫딜 렌더 오류 0 ({ext_errors[:2]})")
                ctx.close()
            browser.close()
    finally:
        httpd.shutdown()

    print("\n" + ("지역 사이트 검증 통과" if not failures else f"실패 {len(failures)}건"))
    for f in failures:
        print(" -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
