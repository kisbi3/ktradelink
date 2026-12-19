# 키 없이 체결을 시험하고 모의투자 시세 연결 준비하기

지금은 **1단계만으로 매매 흐름을 재현**할 수 있습니다. 2단계의 신청은
증권사의 모의 시세를 직접 받을 때 필요합니다. 3단계에서도 체결과 잔고는
프로그램 내부에서만 계산합니다. 증권사 모의계좌에 주문을 내거나
잔고를 읽는 기능은 없습니다.

## 1. 합성 호가로 매수부터 매도까지

[설치 방법](preflight.ko.md)에 따라 Python SDK와 같은 소스의 네이티브
모듈(계약 버전 7)을 설치합니다. 기존 버전 6은 다시 빌드해야 합니다.
저장소 루트에서 실행합니다.

```bash
python tools/simulate_trades.py
python tools/paper_smoke.py --broker kiwoom --book
python tools/paper_smoke.py --broker kis --book
```

첫 명령은 한국투자·키움·LS·DB·토스·메리츠에 같은 가상 시나리오를
적용합니다. 토스는 명시적으로 `BROKER_COMPOSITE`를 사용하며 나머지는
`KRX`로 설정합니다. 두 번째와 세 번째는 모의 서버용 요청 경로와 디코더를
확인한 뒤 합성 호가로 1주를 체결합니다. 세 명령 모두 키가 필요 없고
성공하면 `sent=no`를 표시합니다. 실패해도 외부로 전송하지 않습니다.

| 합성 시나리오 | 결과 |
| --- | --- |
| 현금 1,000원, 가상 수수료 매수·매도 각각 10bp | 101원 지정가 5주에 505.505원 예약 |
| 다음 매도 호가가 100원 2주, 101원 1주 | 3주 매수, 남은 2주에 202.202원 예약 |
| 미체결 2주 취소 | 가용 현금 698.699원 |
| 다음 매수 호가 105원에 3주 시장가 매도 | 잔여 0주, 수수료 합계 0.616원, 현금 1,013.384원, 실현손익 13.384원 |

가격과 수량은 모두 합성값입니다. 10bp는 예시로 정한 0.1%입니다.
실제 수수료, 세금, 호가 단위, 앞선 대기 물량, 시장 충격과 지연은 반영하지 않습니다.

### Python에서 주문 한 건 다루기

```python
from decimal import Decimal
from ktradelink import simulation
from ktradelink.models import OrderBook, OrderBookLevel

engine = simulation.PaperEngine("kiwoom", initial_cash=Decimal("1000"), fee_bps=10)
engine.submit("005930", "buy", 5, client_order_id="entry", limit_price=Decimal("101"))
book = OrderBook(
    "005930", "KRX", "kiwoom", bids=(),
    asks=(OrderBookLevel(Decimal("100"), 2), OrderBookLevel(Decimal("101"), 1)),
)
fills = engine.on_book(book, sequence=1)
assert engine.order("entry").status == "partially_filled"
assert engine.cancel("entry").remaining == 2
assert engine.balance().available_cash == Decimal("698.699")
assert engine.position("005930").quantity == 3
```

- 한 엔진을 한 실행 흐름에서 사용합니다. 주문 제출 후 **다음** 호가를
  넘겨야 체결됩니다. `sequence`는 엔진 전체에서 이전보다 큰 0 이상의 정수입니다.
  출처 시각이 있다면 같은 종목의 직전 시각보다 커야 합니다. 시각이 없는
  호가는 같은 데이터를 새 번호로 재사용하지 마세요. 매번 새 호가 잔량으로 처리합니다.
- 시장가 우선, 그다음 유리한 지정가 순, 같은 가격이면 제출 순입니다.
  같은 호가 잔량은 한 이벤트 안에서 한 번만 씁니다. 지정가 잔량은 취소까지
  유지하며 시장가 잔량은 해당 종목의 다음 호가 처리 직후 만료됩니다.
- 시장가 매수에는 수수료를 포함한 `max_spend=Decimal("...")`를 지정합니다.
  시장가 매도는 가격과 예산을 생략합니다. 공매도·신용은 지원하지 않습니다.
  보유 원가는 선입선출 방식이며 매수 수수료를 포함합니다.
- 금액은 `Decimal`로 입력합니다. 가격은 소수점 이하 8자리까지, 수수료 포함
  장부는 12자리까지 정확하게 계산합니다. `fee_bps`는 0부터 9999 사이의
  정수이며 기본값은 0입니다. 계좌별 수수료를 자동으로 가져오지 않습니다.
- `client_order_id`는 영문·숫자·밑줄·하이픈으로 1~64자입니다. 같은 엔진에
  같은 ID와 내용을 제출하면 기존 주문 상태를 반환합니다. 내용이 다르면
  거절합니다. `order(id)`, `open_orders`, `fills`로 조회합니다. 모든 상태는
  메모리에만 존재하며 프로세스를 다시 시작하면 사라집니다.

## 2. 공식 모의투자 키 신청

둘 중 계좌가 있는 증권사 하나로 시작하세요. 아래는 2026-12-19 KST에 공개
안내에서 확인한 절차입니다. [확인 자료와 한계](../brokers/paper-readiness-2026-12-19.md)를
함께 참고하세요. 로그인과 본인인증은 본인이 공식 사이트나 앱에서 진행합니다.

### 키움증권 REST API

1. 키움증권 계좌가 필요합니다. [모의투자 이용안내](https://openapi.kiwoom.com/intro/mockInvestInfo)의
   **국내 모의투자 바로가기**로 이동합니다. 홈페이지에서는 모의투자 → 상시모의투자
   → 주식/선물옵션 → 안내에서 참가합니다.
2. [REST API 서비스 이용안내](https://openapi.kiwoom.com/intro/serviceInfo)를
   열어 로그인하고 API 사용을 신청합니다. **모의투자 App Key 관리** 탭을 선택합니다.
3. 프로그램을 실행할 PC나 서버에서 외부로 접속할 때 쓰는 공인 IP를 등록합니다.
   계좌 등록하기에서 모의계좌를 선택하고 화면의 본인 확인과 SMS 인증을 완료합니다.
4. App Key와 App Secret은 **한 번만 다운로드**할 수 있습니다. 보관할 곳을
   먼저 준비하세요. 내려받은 파일명에 계좌번호가 들어가므로 파일이나 화면을
   채팅, 이슈, 저장소에 올리지 마세요.

### 한국투자증권 KIS

1. [공식 모의투자 FAQ](https://securities.koreainvestment.com/main/customer/support/_static/TF04fg000000.jsp?mctgr=04)에
   따라 한국투자 앱에서 메뉴 → 주식 → 모의투자 → 모의투자 참가신청을 선택합니다.
   홈페이지에서는 트레이딩 → 모의투자 → 주식/선물옵션 모의투자 →
   모의투자안내 → 신청/재도전으로 이동합니다.
2. [공식 SDK의 신청 안내](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/README.md)에
   따라 한국투자증권 계좌와 ID 연결을 확인하고 홈페이지 또는 앱에서 Open API
   서비스를 신청합니다. [KIS Developers](https://apiportal.koreainvestment.com/)에서
   **모의투자용** App Key와 App Secret을 확인합니다. 실전용과 따로 관리합니다.
3. KIS의 토큰 만료 문자열이 어느 시간대를 사용하는지 증권사에 확인합니다.
   확인하기 전에는 기본 로컬 점검까지만 실행하세요.

## 3. 키 발급 후 시세 1건으로 로컬 체결 확인

[모의투자 시세 점검 절차](paper-smoke.md)에 따라 **선택한 증권사의 모의 인증 및
호가 조회 승인을 받은 경우에만** 개인 단말에서 실행합니다. 키움의 예입니다.

```bash
python tools/paper_smoke.py --broker kiwoom --book --send-paper
```

`READ PAPER BOOK kiwoom 005930`을 확인하고 숨김 입력창에 모의 키와 시크릿을
각각 입력합니다. 계좌번호는 입력하지 않습니다. KIS는 증권사를 `kis`로 바꾸고
확인한 `--kis-expiry-offset=±HH:MM`을 추가해야 합니다. 프로그램은
모의 토큰 발급 최대 1회와 KRX 요청 종목 005930의 호가 조회 최대 1회만 시도합니다.
실패하면 자동으로 재시도하거나 다른 서버로 연결하지 않습니다.

`source=paper`는 모의 시세 조회 결과를 사용했다는 표시입니다.
`order_route=local`은 가상 현금 100만 원으로 1주를 사는 계산이 로컬에서만
이뤄졌다는 뜻입니다. 매도 잔량이나 예산이 부족할 때 `local_status=expired`가
나올 수 있습니다. `filled`와 `expired` 모두 증권사의 주문·체결 확인이 아닙니다.
시세 출처·시각·지연이나 계좌별 이용 권한은 별도로 확인해야 합니다.
