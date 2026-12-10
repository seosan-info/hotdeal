# 오늘의 핫딜 — 쿠팡 파트너스 오픈 API 핫딜 페이지

쿠팡 파트너스 **오픈 API만** 써서 골드박스·카테고리 베스트·쿠팡PL 상품을 모으고,
모든 링크를 덕환 님 계정(`lptag=AF3458423`) 딥링크로 바꿔 `deals.json` 을 만든 뒤
정적 페이지(`index.html`)로 보여 준다. 크롤링(폴센트 포함)은 쓰지 않는다.

## 폴더 구조 (저장소 루트에 그대로 올린다)

```
index.html                        핫딜 UI (모바일 퍼스트, 390/768/1280)
deals.json                        페이지가 읽는 데이터 (스크립트가 갱신)
update_deals.py                   수집·딥링크·JSON 생성 (표준 라이브러리만 사용)
data/cache.json                   단축링크·가격이력·API 경로 기억 (커밋해서 이어 씀)
assets/og.png                     og:image (1200x630)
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

함께 손본 것: 배치 50개(API 최대), 상품 URL 은 `https://www.coupang.com/vp/products/{id}` 형식,
호출 예산·429 중단, `rCode`/HTTP 둘 다 확인, 401·403 은 재시도 없이 즉시 중단.

## 종료 코드

| 코드 | 뜻 | 워크플로우 |
| --- | --- | --- |
| 0 | 정상 | 커밋 |
| 2 | 수집 결과가 5개 미만이라 직전 파일 유지 | 경고만 남기고 성공 처리 |
| 3 | API 키 환경변수 없음 | 실패 |
| 4 | 429(호출 한도) 또는 API 오류로 중단, 직전 파일 유지 | 실패 |
| 5 | 401/403 — 키 미등록·권한 없음 | 실패 |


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
- **호출 예산**: 실행당 기본 24회(`--max-calls`). 골드박스 1 + 쿠팡PL 1 + 베스트 6 + 딥링크 2 수준이다.
  429 를 만나면 남은 호출을 중단하고 **직전 deals.json 을 그대로 둔다**(종료 코드 4).
- **안전장치**: 수집 결과가 5개 미만이면 파일을 덮어쓰지 않는다(종료 코드 2). 워크플로우는 이를 경고로 처리한다.
- **가격·할인율**: API 는 정가를 주지 않으므로, 이 페이지가 직접 관측한 가격 이력(`data/cache.json`)의
  최고가를 정가로 삼아 할인율을 계산한다. 3회 이상 관측했고 지금이 그중 최저면 `관측최저` 배지를 단다.
  쿠팡 전체의 역대 최저가를 보증하는 표시는 쓰지 않는다.
- **링크 없는 상품은 내보내지 않는다**(수수료가 붙지 않는 링크로 보내지 않기 위해).

## UI

- 상단 대가성 문구 고정(sticky), 푸터에 추가 고지.
- 카테고리 칩 · 할인율(10/20/30/40%↑) · 관측최저 필터, 상품명 검색, 정렬 5종, 더 보기.
- 필터 상태는 주소(`?q=&c=&d=&low=&s=`)에 남아 공유·새로고침에 유지된다.
- `deals.json` 을 못 불러오면 페이지에 동봉된 예시 6건으로 대체 렌더한다.
- `scripts`/CDN 의존 없음. 외부 요청은 상품 이미지와 쿠팡 링크뿐.
