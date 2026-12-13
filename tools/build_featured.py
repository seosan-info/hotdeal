#!/usr/bin/env python3
"""featured.json 생성기 (2026-12-13).

- litt.ly/coupanghalin 공개 페이지(22개 특가 카드) + 스레드 업로드 기록(notes.md 133~142번)에서
  이미 단축 링크와 실측 가격·할인율이 확인된 20%↑ 상품만 수록한다.
- 쿠팡 파트너스 API(deeplink) 호출 0회. 새 링크 생성 없음(기존 보유 단축 링크 재사용만).
- 이미지: coupangcdn 썸네일(공개 CDN)은 그대로 참조, cdn.litt.ly 업로드 이미지는 assets/featured/ 로 복사.
"""
import json
import pathlib
import re
import shutil
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
if not (ROOT / "index.html").exists():
    ROOT = ROOT.parent
ASSETS = ROOT / "assets" / "featured"
ASSETS.mkdir(parents=True, exist_ok=True)

# litt.ly 카드: slug, 원본 제목, 가격, 정가, 링크코드, 이미지, 분류
LITTLY = [
    ("prosh-dishwasher", "프로쉬 올인원 베이킹소다 식기세척기 세제 30p 3개", 25650, 68700,
     "jd1UIf511o", "cdn:JfrujNxYHvci8aOoUsw5i2MhsicrCSBf", "주방용품", "생활·주방", ["역대급"]),
    ("cetaphil-baby-lotion", "세타필 베이비 데일리 로션 400ml", 8920, 19500,
     "jq1ciwR5q0", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/4015727893534-22bb65af-b241-4be3-8f86-5004c5cc47af.jpg", "출산/유아", "출산·유아", ["역대급"]),
    ("budsia-step", "버드시아 논슬립 2단 디딤대 (연그레이)", 9900, 25000,
     "jknBKQ2e2S", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/vendor_inventory/2283/398f6a2ee59785724ede280a9291b03cc2c385ad134cd86e8af37a48d3ea.jpg", "출산/유아", "출산·유아", ["역대급"]),
    ("pinkfong-hangulbus", "핑크퐁 한글버스", 34110, 60000,
     "i9tlU3oeAK", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/vendor_inventory/7507/c5f064ed5c566efffeddd661bbad1d3ec93c0caf2199b2422742c37c0efb.jpg", "출산/유아", "출산·유아", []),
    ("naturelove-baby-detergent", "네이쳐러브메레 유아세제 1.3L 8개", 22700, 75600,
     "jc1NV0gDiS", "cdn:khHy0WTyaRJZgCSD4jcBB2uYk6aDPhs7", "출산/유아", "출산·유아", []),
    ("jordan-toothbrush", "조르단 스텝 1단계 영유아칫솔 6개", 13900, 23400,
     "jmAPrkuZ2a", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/713135643207035-3f5579a1-7239-414e-bde6-542df0dfdd16.jpg", "출산/유아", "출산·유아", []),
    ("paperplane-boots", "페이퍼플레인키즈 아동 방수 털부츠", 22660, 46900,
     "jammtk5fAO", "cdn:7xMk3twNXhGte8Qjt7T0CWovzbRQpD8o", "출산/유아", "출산·유아", []),
    ("locknlock-baby-food", "락앤락 바로한끼 이유식 용기 230ml 3개", 10700, 22600,
     "i9fakksUyO", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/155298035342028-0930420e-f71d-4643-b347-ad8e974335f8.jpg", "출산/유아", "출산·유아", []),
    ("pril-dishsoap", "프릴 시크릿오브 베이킹소다 주방세제 700ml 2개", 9630, 19000,
     "jpmJdxFp5E", "cdn:KSkAj2ZTzakj5MDDdafTo78UbntsR29r", "주방용품", "생활·주방", []),
    ("cetaphil-lotion", "세타필 모이스춰라이징 로션 591ml", 12100, 24500,
     "jfoQUlQm4G", "cdn:DOUqkmiXqpsEjYc1kj9ryNa6gheJkhSk", "뷰티", "패션·뷰티", []),
    ("persil-capsule", "퍼실 디스크 캡슐세제 26개입", 14030, 32900,
     "jccTmwxZpQ", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/2026/10/07/9/1/627766f5-a1a0-443e-a2e1-6a750d4e6a15.jpg", "생활용품", "생활·주방", []),
    ("2080-toothpaste", "2080 진지발리스 허벌민트 잇몸치약 10개", 14740, 30000,
     "jb1PxSgFiK", "cdn:7fBdnJXI1IlJuubBRfRc20Qz4D1Q9cX4", "생활용품", "생활·주방", []),
    ("missha-cleansing", "미샤 수퍼아쿠아 클렌징폼 200ml 2개", 9040, 20000,
     "i9GhBqkaPc", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/24592501191712-640f005a-7bf8-4917-ac70-fefb101a5868.jpg", "뷰티", "패션·뷰티", []),
    ("modernhouse-tableware", "모던하우스 어반 12피스 식기세트", 23650, 49900,
     "jasW9hiVc4", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/rs_quotation_api/jo4ebzra/422e3213307b470aaee9949702d84b3b.jpg", "주방용품", "생활·주방", []),
    ("eva-windproof", "다샵 창문 지퍼식 EVA 방풍비닐 (180x150)", 13900, 39490,
     "i26cUkUlyu", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/3046514625929009-a3096151-8d8e-49f7-a317-141650fca29a.jpg", "생활용품", "생활·주방", []),
    ("outing-tree", "아웃팅 풍성 빽빽 크리스마스 트리 1.5m", 27040, 59900,
     "i7yK8TDKiy", "cdn:BcF8iRO7DtBHQ3niKANyXFDO7rnGt9aN", "생활용품", "생활·주방", []),
    ("snuggle-softener", "스너글 섬유유연제 허거블 코튼 2.6L 2개", 20160, 46800,
     "i2GzKLwb4m", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/32078140517252-9690145f-935b-4aaf-bc7c-40aedc5cd46d.png", "생활용품", "생활·주방", []),
    ("nespresso-vertuo", "네스프레소 버츄오 팝 커피머신", 81000, 219000,
     "jcfTsADAn6", "cdn:lxaJhetUsjVCyrIeNEcorQ8HEMVkClJZ", "가전디지털", "가전·디지털", []),
    ("minix-blender", "미닉스 더플렌더 Max 음식물처리기 3L", 419000, 759000,
     "jmrjijQ9qS", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/retail/images/2025/10/29/18/1/938da6ce-cc2c-47e8-9134-e1a0fdafcae2.jpg", "가전디지털", "가전·디지털", []),
    ("tefal-magichands", "테팔 인덕션 매직핸즈 스테인리스 3종 세트", 66560, 201000,
     "jcD5GCIVW0", "cdn:PrQAv8oKYkFgfFFmp2A3pAcqtQ4XL01L", "주방용품", "생활·주방", []),
    ("tefal-mat-pan", "테팔 매트 프라이팬 3종 세트", 65970, 197500,
     "i80GkH2cCq", "cdn:CPq1zeNWh9y26aq637dH99p3xK5whE8z", "주방용품", "생활·주방", []),
    ("hanil-electric-blanket", "한일의료기 탄소열선 고급 전기요 S (67.5x180cm)", 24900, 74500,
     "i4lfCpU2oe", "https://thumbnail.coupangcdn.com/thumbnails/remote/640x640ex/image/vendor_inventory/8763/ce7500950a2aeb406682772ae23e468842d3e37373ba4adc6ceb527044b2.jpg", "가전디지털", "가전·디지털", []),
]

# 스레드 업로드 기록(notes.md)에서 실측 확인된 상품: slug, 이름, 가격, 정가, 링크, 로컬이미지, 분류
NOTES = [
    ("tamsa-pad", "탐사 실속형 배변패드 50x40cm 100매", 6190, 10490,
     "jphOuhvg6u", "browser/tamsa_pad_1212-2026-12-12-090715.png", "반려/애완용품", "기타", []),
    ("dahyang-duck", "다향 1등급 훈제 오리 슬라이스 600g", 10450, 16900,
     "jphOujTrgG", "browser/dahyang_duck_1212-2026-12-12-103546.png", "식품", "식품·생필품", []),
    ("bagensteiger-tray", "바겐슈타이거 연마제 없는 스텐 사각 트레이 세트 No.04", 12490, 33400,
     "jpwZ16b5wq", "browser/bagensteiger_tray_1212-2026-12-12-120531.png", "주방용품", "생활·주방", []),
    ("philips-lint", "필립스 보풀제거기 GC-026 (블루)", 11900, 25000,
     "jphOuRAAc8", "browser/philips_lint_1212-2026-12-12-133445.png", "가전디지털", "가전·디지털", []),
    ("nuart-holder", "누아트 태블릿 스마트폰 침대 자바라 거치대 (JABARA-75)", 9900, 22800,
     "jqW3aItlZY", "browser/nuart_holder_1213-2026-12-13-073355.png", "가전디지털", "가전·디지털", []),
    ("modacasa-blanket", "모다까사 한파용 자가발열 토끼털 극세사 양면 겨울이불 (150x200cm)", 26070, 34450,
     "jrb4cFmq5I", "browser/modacasa_blanket_1213-2026-12-13-120445.png", "가구/홈인테리어", "생활·주방", []),
    ("tapo-c210", "티피링크 타포 Tapo C210 360도 회전형 2K 홈카메라", 36600, 54900,
     "jrb4dw9n6O", "browser/tapo_c210_1213-2026-12-13-133354.png", "가전디지털", "가전·디지털", []),
]


def download(url: str, dest: pathlib.Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (hotdeal-curation)"})
    with urllib.request.urlopen(req, timeout=30) as res:
        data = res.read()
    dest.write_bytes(data)


def main() -> None:
    items = []
    for slug, name, price, orig, code, img, cat, group, badges in LITTLY:
        if img.startswith("cdn:"):
            mid = img[4:]
            fname = f"{slug}.jpg"
            dest = ASSETS / fname
            if not dest.exists():
                download(f"https://cdn.litt.ly/images/{mid}?s=400x400", dest)
            image = f"./assets/featured/{fname}"
        else:
            image = img
        disc = round((1 - price / orig) * 100)
        items.append(dict(id=f"f-{slug}", name=name, price=price, originalPrice=orig, discount=disc,
                          image=image, category=cat, group=group, badges=list(badges),
                          rocket=False, freeShipping=False, source="featured",
                          url=f"https://link.coupang.com/a/{code}", featured=True,
                          asOf="2026-12-13", linkSource="litt.ly"))

    for slug, name, price, orig, code, img, cat, group, badges in NOTES:
        fname = f"{slug}.jpg"
        dest = ASSETS / fname
        if not dest.exists():
            shutil.copyfile(ROOT.parents[1] / img, dest)
        disc = round((1 - price / orig) * 100)
        items.append(dict(id=f"f-{slug}", name=name, price=price, originalPrice=orig, discount=disc,
                          image=f"./assets/featured/{fname}", category=cat, group=group,
                          badges=list(badges), rocket=False, freeShipping=False, source="featured",
                          url=f"https://link.coupang.com/a/{code}", featured=True,
                          asOf="2026-12-13", linkSource="threads-notes"))

    # 노트 상품 정가/이름 오타 방지 확인용 출력
    items.sort(key=lambda it: (-it["discount"], it["price"]))
    for i, it in enumerate(items, 1):
        it["featuredRank"] = i

    doc = {
        "schema": 1,
        "site": {"name": "오늘의 핫딜", "url": "https://seosan-info.github.io/hotdeal/", "lptag": "AF3458423"},
        "mode": "curated",
        "generatedAt": "2026-12-13T14:3x+09:00".replace("3x", "30"),
        "updatedLabel": "2026년 12월 13일 14:30",
        "note": "이미 단축 링크·실측 가격이 확인된 20% 이상 고할인 상품만 수록. 쿠팡 파트너스 API 호출 없이 링크 재사용.",
        "counts": {"total": len(items),
                   "hot20": sum(1 for it in items if it["discount"] >= 20),
                   "lowest": sum(1 for it in items if "역대급" in it["badges"])},
        "items": items,
    }
    (ROOT / "featured.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print("featured.json:", len(items), "items, 최저", min(i["discount"] for i in items),
          "최고", max(i["discount"] for i in items))


if __name__ == "__main__":
    main()
