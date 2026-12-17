# 오늘의 핫딜 — 쿠팡 파트너스 오픈 API 핫딜 페이지

쿠팡 파트너스 **오픈 API만** 써서 골드박스·카테고리 베스트·쿠팡PL 상품을 모으고,
모든 링크를 덕환 님 계정(`lptag=AF3458423`) 딥링크로 바꿔 `deals.json` 을 만든 뒤
정적 페이지(`index.html`)로 보여 준다. 크롤링(폴센트 포함)은 쓰지 않는다.

## 폴더 구조 (저장소 루트에 그대로 올린다)

```
index.html                        핫딜 UI (모바일 퍼스트, 390/768/1280)
deals.json                        페이지가 읽는 데이터 (스크립트가 갱신)
featured.json                     상단 초특급 큐레이션 (사람이 관리, 스크립트가 건드리지 않음)
update_deals.py                   수집·딥링크·JSON 생성 (표준 라이브러리만 사용)
data/cache.json                   단축링크·가격이력·API 경로 기억 (커밋해서 이어 씀)
assets/og.png                     og:image (1200x630)
assets/featured/*.jpg             큐레이션 상품 이미지 (400x400)
build_featured.py                 featured.json 생성기 (수록 목록은 이 파일에서 관리)
robots.txt  sitemap.xml  .nojekyll
.github/workflows/update-deals.yml  3시간마다 갱신 + 수동 실행
```

## 처음 한 번만

1. 저장소 `seosan-info/hotdeal` 을 만들고 위 파일을 그대로 올린다.
2. **Settings → Secrets and variables → Actions** 에 두 값을 등록한다.
   - `COUPANG_PARTNERS_ACCESS_KEY`
   - `COUPANG_PARTNERS_SECRET_KEY`
   (값은 `partners.coupang.com` → `#affiliate/ws/tools/open-api` 에서 확인. 코드·로그에 남기지 않는다.)
3. **Settings → Pages** 에서 Source 를 `Deploy from a branch` → `main` / `/ (root)` 로 저장한다.
   잠시 뒤 `https://seosan-info.github.io/hotdeal/` 이 열린다.
4. **Actions → deals-auto-update → Run workflow** 로 한 번 수동 실행해 실제 데이터로 바꾼다.
   `mode` 가 `sample` 이면 화면 위에 미리보기 안내 띠가 남아 있으므로, 실행 뒤 `deals.json` 의
   `"mode": "live"` 를 확인한다.

## 왜 초안(0-update_deals.py)은 딥링크 변환이 실패했나

키 없이 게이트웨이에 직접 물어 확인한 결과다(2026-12-10, 인증 없이 호출).

| 경로 | 응답 | 뜻 |
| --- | --- | --- |
| `POST .../openapi/v1/deeplink` | 401 `Specified key is not registered.` | 경로는 존재, 키만 없음 |
| `POST .../openapi/v1/products/deeplink` | **404 `No exactly matching API specification ... check if you specified URL correctly.`** | **없는 경로** |
| `GET .../v1/products/goldbox` | 401 | 존재 |
| `GET .../v1/products/bestcategories/1016` | 401 | 존재 |
| `GET .../v1/products/coupangPL` | 401 | 존재 |

즉 초안이 `API_BASE`(`.../v1/products`) 뒤에 `/deeplink` 를 붙인 것이 실패 원인이었다.
`.../v1/products/deeplink` 는 404 이므로 배치가 통째로 실패하고, 초안의 "개별 재시도"도 같은
404 를 반복했을 뿐이다. 지금은 정상 경로를 먼저 쓰고, 404 면 다른 표기(`.../openapi/deeplink`)를
한 번 더 시도한 뒤 통한 경로를 `data/cache.json` 에 기억한다.

함께 손본 것: 딥링크 배치는 **20개**(API 실측 상한 — 21개부터 `rCode=400 URL count should be less than or equal 20`),
상품 URL 은 추적 파라미터가 없는 `https://www.coupang.com/vp/products/{id}` 형식,
호출 예산·429/403 즉시 중단, `rCode`/HTTP 둘 다 확인.

2026-12-11 실측: 상품 API 의 `productUrl` 은 `itemId`·추적 파라미터가 붙어 있어 딥링크 변환이
`rCode=400 url convert failed` 로 거부된다. 상품번호만 있는 기본 URL 을 써야 40/40 변환됐다.

## 종료 코드

| 코드 | 뜻 | 워크플로우 |
| --- | --- | --- |
| 0 | 정상 | 커밋 |
| 2 | 수집 결과가 5개 미만이라 직전 파일 유지 | 경고만 남기고 성공 처리 |
| 3 | API 키 환경변수 없음 | 실패 |
| 4 | 429·403·`rCode=403`(호출 한도/차단) 또는 API 오류로 중단, 직전 파일 유지 | 실패 |
| 5 | 401 — 키 미등록·권한 없음 | 실패 |


## 로컬에서 확인

```bash
python3 update_deals.py --selftest        # 네트워크 없이 파이프라인 점검
python3 update_deals.py --mock            # 키 없이 샘플 deals.json 생성
python3 -m http.server 8080               # 이 폴더에서 실행 후 localhost:8080
python3 update_deals.py --dry-run         # 실제 수집만, 파일은 안 씀(딥링크 생략)
python3 update_deals.py                   # 실제 수집 → deals.json
```

## 동작 규칙

- **딥링크 경로**: `POST /v2/providers/affiliate_open_api/apis/openapi/v1/deeplink`.
  초안이 쓰던 `.../v1/products/deeplink` 는 없는 경로(404)였다. 지금은 404 를 만나면
  `.../openapi/deeplink` 표기까지 차례대로 시도하고, 통한 경로를 `data/cache.json` 에 기억한다.
- **응답 판정**: 쿠팡 API 는 HTTP 200 이어도 `rCode` 가 `"0"` 이 아니면 실패로 본다. 둘 다 확인한다.
- **호출 예산**: 실행당 기본 8회(`--max-calls`). 실제 사용은 골드박스 1 + 베스트 3 + 딥링크 2 = 6회다
  (쿠팡PL 은 기본 생략, `--with-coupangpl` 로 포함). 호출 사이 최소 1.5초 간격을 둔다.
- **한도 초과 시**: HTTP 429·403 또는 `rCode=403`·`429` 를 만나면 **재시도도, 다음 엔드포인트 호출도,
  경로 재시도도 없이 즉시 전체를 멈추고** 직전 deals.json·cache.json 을 그대로 둔다(종료 코드 4).
  쿠팡 파트너스는 초과 3회 누적 시 이용이 제한되므로, 실패한 실행을 자동으로 다시 돌리지 않는다.
- **딥링크**: 실행당 최대 40개(20개씩 2배치). 이미 변환된 링크는 `data/cache.json` 과 직전 `deals.json` 의
  `url` 을 재사용하므로 같은 상품을 다시 요청하지 않는다.
- **안전장치**: 수집 결과가 5개 미만이면 파일을 덮어쓰지 않는다(종료 코드 2). 워크플로우는 이를 경고로 처리한다.
- **가격·할인율**: API 는 정가를 주지 않으므로, 이 페이지가 직접 관측한 가격 이력(`data/cache.json`)의
  최고가를 정가로 삼아 할인율을 계산한다. 3회 이상 관측했고 지금이 그중 최저면 `관측최저` 배지를 단다.
  쿠팡 전체의 역대 최저가를 보증하는 표시는 쓰지 않는다.
- **링크 없는 상품은 내보내지 않는다**(수수료가 붙지 않는 링크로 보내지 않기 위해).
- **노출 순위**: `demand_score` 기준 — 로켓배송·골드박스이면서 3만 원 이하인 생필품·식품·육아·생활소모품을
  위로, 10만 원 이상 고가 상품과 특수·비인기 영양제류는 아래로. 지역 사이트 `실시간핫딜` 탭은 앞 12개만
  쓰므로 `deals.json` 순서가 곧 그 탭의 노출 순서가 된다.

## 맨 위 12칸 = 실시간 고할인 6 + 고정 생필품 6 · 할인율 내림차순 (2026-12-17 개정)

`compose_top()` 이 `items` 순서를 다시 세운다. `hotdeal` 메인(`topRank` 정렬)과 지역 사이트
`실시간핫딜` 탭(`items` 앞 12개)이 같은 순서를 쓴다. 새 API 호출은 없다(이미 받은 상품에서 고르기만).

**2026-12-17 개정 이유**: 쿠팡 오픈 API 가 정가(`originalPrice`)를 주지 않는 상품이 많아 `best` 의 상당수가
0~4% 로 찍혔고, 그 상시 정가 상품(서울우유 요거트 4% · 곰곰 구운란 3% · 브리타 필터 1% · 설향 딸기 0%)이
`topRank` 1·3·5·7 에 섞여 "진짜 핫딜이 없다"는 지적이 나왔다. 그래서 **맨 위 후보의 최소 할인율을 20%로
올리고(`DAILY_MIN_DISCOUNT`), 순서를 할인율 내림차순으로 잡고, 후보가 모자라면 큐레이션 고할인으로 채운다.**

- **실시간 고할인 6** (`pick_daily`): 매일 바뀐다. `daily_pick_ok()` 로 거른 뒤 **할인율 내림차순**으로
  6개를 고르고, **같은 품목(화장지·세제·계란…)은 한 칸만** 쓴다(`기타` 품목은 여러 칸 허용).
  - 거르는 것: **할인율 20% 미만**(0~4% 저할인 `best`·`goldbox` 차단), 큐레이션(`featured`) 상품,
    골드박스·베스트가 아닌 것, `식품·생필품 / 생활·주방 / 가전·디지털 / 출산·유아` 밖,
    `식품·로켓프레시·생활용품·주방용품·출산/유아·가전디지털` 밖, **3,000원 미만**,
    **6만 원 초과**, 링크 없는 것, 영양제류, 잡화·장식·전자 액세서리(`깔창·슬리퍼·운동화·
    가제손수건·스티커·완구·트리·방풍비닐·침대패드·거치대·마우스·케이블·충전기·고데기·
    전기요·커피머신·식기세트` 등).
  - 점수 `daily_score`: `demand_score` + 5,000~30,000원 가점(+2, 5,000원 미만 -2) + **할인율 단계 가점
    (50%↑ +10, 40%↑ +8, 30%↑ +6, 20%↑ +4)** + 품목 가점(화장지·세제·섬유유연제·치약·칫솔·주방세제·
    계란·우유·과일 +3, 채소·김·반찬·정수기필터 +2 …). 같은 할인율일 때만 점수가 순서를 가른다.
- **고정 생필품 6** (`pick_curated`): `CURATED_TOP_IDS` 에 적힌 큐레이션 6종을 그대로 쓴다
  (유아세제·캡슐세제·섬유유연제·잇몸치약·주방세제·훈제오리). 그 상품이 `featured.json` 에서 빠지거나
  실시간 가격 확인으로 할인율이 20% 아래로 내려가면 `featuredRank` 순으로 채운다. 매일 바뀌지 않는다.
- **모자란 칸 채우기** (`pick_top_fill`): 실시간 20%↑ 후보가 6개에 못 미치면 큐레이션 중 할인율 높은 순으로
  남은 칸을 채운다(같은 품목·같은 브랜드는 한 칸만). 그래서 맨 위 12칸은 **언제나 할인율 20% 이상**이다.
- **배치**: 실시간 6 + 고정 생필품 6을 합쳐 **할인율 내림차순**(같은 할인율이면 실시간 → 가격 → 이름)으로
  1~12번을 매긴다. 각 항목에 `top: true`, `topRank: 1~12` 가 붙고 나머지는 큐레이션(±)→`rank_key` 순.
- 로컬 확인: `python3 update_deals.py --merge-featured-only` (API 0회, 지금 `deals.json` 으로 바로 재배치)

## 초특급 큐레이션 (`featured.json`)

`update_deals.py` 가 3시간마다 `deals.json` 을 덮어써도 상단 고할인 큐레이션은 남아야 하므로
별도 파일로 둔다. **2026-12-13부터는 `update_deals.py` 가 `deals.json` 을 저장하기 직전에
`featured.json` 을 `items` 맨 앞에 합쳐 쓴다**(API 호출 0회). 그래서 지역 사이트의 `🔥 실시간핫딜`
탭처럼 `deals.json` 하나만 읽는 화면에서도 고할인 29종이 바로 상단에 뜬다.
`index.html` 은 `deals.json` → `featured.json` 순으로 읽어 **URL·상품명 기준 중복을 제거**하고,
맨 위 12칸은 `deals.json` 이 정한 `topRank` 순서를 그대로 쓴다(2026-12-17부터 실시간 고할인 6 +
고정 생필품 6, 할인율 내림차순). 나머지 큐레이션은 그 아래 `featuredRank` 순으로 이어진다.

병합 규칙(2026-12-13 확정)
- 이미지: `./assets/featured/…` 같은 상대경로는 `https://seosan-info.github.io/hotdeal/assets/featured/…`
  절대 URL 로 바꿔 넣는다(지역 사이트는 상대경로 이미지를 버리므로).
- 중복: 같은 상품(`url`·`id`·상품명)이 실시간 목록에도 있으면 **실시간 API 의 `price` 로 덮어쓰고**
  큐레이션 `originalPrice` 대비 `discount` 를 다시 계산한다(실시간 가격 ≥ 정가면 `discount: 0`·`originalPrice: 0`,
  할인율이 20% 미만이 돼도 최신 가격을 우선). 실시간 쪽 항목은 빼고 `rocket`·배지·이미지는 큐레이션 카드로 옮긴다.
- 카운트: `counts.total`·`counts.featured`·`groups` 는 합쳐진 결과로 다시 센다.
- `featured` 상품의 `asOf`(확인 날짜)는 카드에 `12/13 확인가` 라벨로 표시된다.
- 수동 재생성(API 없이): `python3 update_deals.py --merge-featured-only` (끄기: `--no-featured`)
- 검증: `python3 tools/verify_v2.py` (및 `tools/verify_regional.py` — 지역 사이트 탭 확인)

- 수록 기준: **이미 단축 링크(`https://link.coupang.com/a/...`, `lptag=AF3458423`)와 실측 가격·할인율이
  확인된 20% 이상 상품만.** 새 링크가 필요하면 `deeplink API`·`partners.coupang.com` 을 대량 호출하지 말고
  이미 발급된 링크 풀에서 매칭되는 것만 쓴다.
- 필드: `name`, `price`, `originalPrice`, `discount`, `image`, `category`, `group`,
  `badges`(`역대급` 은 실제로 역대 최저가로 확인된 것만), `url`, `featured: true`, `featuredRank`(1=맨 위).
- 이미지: `assets/featured/` 에 400x400 으로 두고 `./assets/featured/…` 상대경로로 참조한다.
  (배포되는 `deals.json` 안에서는 절대 URL 로 바뀐다.) 쿠팡 CDN 썸네일은 공개 URL 을 그대로 써도 된다.
  외부 페이지를 긁어 오지 않는다.
- 추가·수정: `build_featured.py` 의 `LITTLY` / `NOTES` 목록을 고치고 `python3 build_featured.py`
  (이미지가 없으면 내려받아 `assets/featured/` 에 저장하고 `featured.json` 을 다시 만든다).
- 상품이 품절·가격 변동이면 해당 항목을 지우거나 새 링크·가격으로 바꾼다. 12월 13일 기준 29종(24~70%).

## UI

- 상단 대가성 문구 고정(sticky). 푸터에는 추적 링크·확인 안내만 두고 중복 대가성 문장은 두지 않는다.
- 카드에는 가격 숫자 없이 `실시간 특가 확인 →` 버튼만 둔다(API 가격과 실제 와우/즉시할인가가 달라 오해를 줄이기 위해).
  ※ 2026-12-13 개편: 실측 가격이 있는 큐레이션 카드는 `57% 14,030원 32,900원` 처럼 할인율·가격·정가를 함께 보여 준다.
- **폴센트 스타일 개편(2026-12-13)**
  - 상단 `🚨 20% 이상 초특급 핫딜` 배너 + `초특급 / 역대급최저 / 골드박스` 요약 칩(누르면 바로 필터).
  - `지금 급하락 TOP 10` 가로 스크롤 레일(할인율 높은 순, 순번 배지).
  - 필터 칩: `전체` · `🔥 20%↑ 초특급` · `🏷️ 역대급최저` · `📦 로켓배송` · `✨ 골드박스` + 카테고리 줄.
  - 기본 정렬 `초특급 추천순` = 큐레이션(순번) → 20%↑ 할인율순 → 실수요 점수.
  - **10% 미만 할인은 % 배지를 띄우지 않는다**(골드박스·관측최저 배지만 표시).
- 카테고리 칩 · 배너 요약 칩 · 검색, 정렬 5종, 더 보기.
- 필터 상태는 주소(`?q=&c=&hot=&low=&ro=&gold=&s=`)에 남아 공유·새로고침에 유지된다.
- `deals.json` 을 못 불러오면 페이지에 동봉된 예시 3건으로 대체 렌더한다(큐레이션은 `featured.json` 만 있으면 같이 뜬다).
- `scripts`/CDN 의존 없음. 외부 요청은 상품 이미지와 쿠팡 링크뿐.
