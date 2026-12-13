#!/usr/bin/env python3
"""GitHub Actions 가 실제로 돌리는 경로(수집 → 딥링크 → deals.json 저장)에서
featured.json 병합이 제대로 붙는지, 가짜 API 서버로 확인한다.

  · 바깥 네트워크·쿠팡 API 호출 0회 (CoupangAPI 를 가짜 객체로 바꿔 끼운다)
  · 임시 디렉터리에 update_deals.py + featured.json 을 복사해 돌리므로 저장소 파일은 건드리지 않는다

사용
  python tools/selftest_live_merge.py
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
if not (ROOT / "update_deals.py").exists():
    ROOT = ROOT.parent

PRODUCTS = {
    "goldbox": [
        {"productId": 1111111111, "productName": "테스트 롤화장지 3겹 30롤", "productPrice": 15900,
         "productImage": "https://img.example/1.jpg", "categoryName": "생활용품", "isRocket": True,
         "productUrl": "https://www.coupang.com/vp/products/1111111111"},
        # 큐레이션과 같은 상품(URL 이 같음) — 실시간 가격으로 덮어써야 한다
        {"productId": 2222222222, "productName": "타포 360도 회전형 2K 홈카메라", "productPrice": 45900,
         "productImage": "https://img.example/2.jpg", "categoryName": "가전디지털", "isRocket": True,
         "productUrl": "https://www.coupang.com/vp/products/2222222222"},
    ],
    "best": [
        {"productId": 3333333333, "productName": "테스트 샴푸 1L", "productPrice": 11900,
         "productImage": "https://img.example/3.jpg", "categoryName": "생활용품", "isRocket": False,
         "productUrl": "https://www.coupang.com/vp/products/3333333333"},
        {"productId": 4444444444, "productName": "테스트 이유식 용기 3개", "productPrice": 10700,
         "productImage": "https://img.example/4.jpg", "categoryName": "출산/유아동", "isRocket": False,
         "productUrl": "https://www.coupang.com/vp/products/4444444444"},
        {"productId": 5555555555, "productName": "테스트 주방세제 700ml 2개", "productPrice": 9630,
         "productImage": "https://img.example/5.jpg", "categoryName": "주방용품", "isRocket": False,
         "productUrl": "https://www.coupang.com/vp/products/5555555555"},
    ],
}


class FakeAPI:
    """쿠팡 API 대신 정해진 응답만 돌려주는 객체(호출 수는 실제처럼 센다)."""

    def __init__(self, access, secret, budget=24, sub_id=""):
        self.calls = 0
        self._product_tpl = "/v2/providers/affiliate_open_api/apis/openapi/v1/products/{ep}"
        self._deeplink_tpl = "/v2/providers/affiliate_open_api/apis/openapi/v1/deeplink"

    def goldbox(self):
        self.calls += 1
        return json.loads(json.dumps(PRODUCTS["goldbox"]))

    def best(self, category_id):
        self.calls += 1
        return json.loads(json.dumps(PRODUCTS["best"]))

    def deeplink(self, targets):
        self.calls += 1
        out = {}
        for pid, _ in targets:
            url = {"2222222222": "https://link.coupang.com/a/jrb4dw9n6O"}.get(pid, f"https://link.coupang.com/a/t{pid}")
            out[pid] = url
        return out


def main() -> int:
    work = pathlib.Path(tempfile.mkdtemp(prefix="hotdeal-live-"))
    try:
        shutil.copy2(ROOT / "update_deals.py", work / "update_deals.py")
        shutil.copy2(ROOT / "featured.json", work / "featured.json")

        spec = importlib.util.spec_from_file_location("update_deals_live", work / "update_deals.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)          # type: ignore[union-attr]
        mod.CoupangAPI = FakeAPI
        mod.time.sleep = lambda *_: None
        import os
        os.environ["COUPANG_PARTNERS_ACCESS_KEY"] = "test-access"
        os.environ["COUPANG_PARTNERS_SECRET_KEY"] = "test-secret"

        code = mod.main(["--out", str(work / "deals.json"), "--categories", "1014"])
        if code != 0:
            print(f"✗ 실행 실패 (exit {code})")
            return 1

        doc = json.loads((work / "deals.json").read_text("utf-8"))
        feat = json.loads((work / "featured.json").read_text("utf-8"))["items"]
        items = doc["items"]
        ok = True

        def check(cond, msg):
            nonlocal ok
            print(("  ✓ " if cond else "  ✗ ") + msg)
            ok = ok and cond

        check(len(feat) > 0, f"featured.json {len(feat)}종")
        check(doc["counts"]["featured"] == len(feat), f"counts.featured {doc['counts']['featured']} = {len(feat)}")
        check(all(i.get("featured") for i in items[:len(feat)]), f"앞 {len(feat)}개가 큐레이션")
        check(not any(i.get("featured") for i in items[len(feat):]), "그 뒤에는 큐레이션 없음")
        check(all(str(i["image"]).startswith("https://") for i in items if i.get("featured")),
              "큐레이션 이미지 전부 절대 URL")
        check(doc["featured"]["apiCalls"] == 0, "병합 자체는 API 호출 0회")
        check(doc["apiCalls"] == 3, f"수집 API 호출 {doc['apiCalls']}회(골드박스1+베스트1+딥링크1)")
        tapo = [i for i in items if i.get("id") == "f-tapo-c210"]
        if tapo:
            t = tapo[0]
            check(t["price"] == 45900 and t["discount"] == 16, f"중복 상품 실시간 가격 반영 {t['price']}원 {t['discount']}%")
            check("골드박스" in t["badges"] and t["rocket"], "중복 상품 배지·로켓 이어받음")
        ids = {str(i.get("id")) for i in items}
        check("2222222222" not in ids, "중복된 실시간 항목(타포)은 목록에서 빠짐")
        check(len(ids & {"1111111111", "3333333333", "4444444444", "5555555555"}) == 4, "중복 아닌 실시간 항목 4건은 유지")
        check(doc["counts"]["total"] == len(items) == len(feat) + 4, f"총 {len(items)}개 = 큐레이션 {len(feat)} + 실시간 4")

        print("\n" + ("실행 경로 검증 통과" if ok else "실행 경로 검증 실패"))
        return 0 if ok else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
