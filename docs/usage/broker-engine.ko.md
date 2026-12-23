# 한 프로그램에서 여러 증권사 시세 조회하기

한 증권사만 쓴다면 [`kt.open_broker`](guide.ko.md#4-연결하기)가 더 간단합니다.
`ktradelink.engine.BrokerEngine`은 같은 환경에서 여러 증권사의 연결을 관리합니다.
키 파일은 `kt.load_credentials("kiwoom", "paper", account="1234")`로 읽어 `credentials`에 넣을 수 있습니다.
등록한 증권사마다 인증 정보와 토큰, 요청 간격, 종목 목록 캐시를 분리합니다.
시세는 기존 SDK의 `Ticker`, `OrderBook`, `Candle`, `Market`으로 받습니다.
[키움 모의 잔고](guide.ko.md#12-모의-계좌-잔고)와 [메리츠 실전 잔고](guide.ko.md#16-메리츠-일봉과-실전-잔고)는
`allow_account=True`를 넣어야 읽을 수 있습니다. 실전 주문은 [키움](guide.ko.md#17-키움-실전-잔고와-주문)과 [메리츠](guide.ko.md#메리츠-실전-주문)만, 따로 허용해야 됩니다.

## 키 없이 먼저 확인하기

[설치 안내](preflight.ko.md)에 따라 같은 소스의 Python SDK와 네이티브 모듈
계약 버전 7을 설치한 뒤 저장소 루트에서 실행합니다.

```bash
python tools/check_connection.py
python tools/paper_smoke.py --broker kiwoom
python tools/paper_smoke.py --broker kis --book
```

첫 명령은 합성 응답을 사용합니다. 6개사 실전 설정과 키움·한국투자 모의 설정의
현재가 경로 8개를 검사하고 나머지 모의 설정 4개가 차단되는지 확인합니다.
뒤의 두 명령은 모의 서버용 요청과 디코더를 로컬에서 점검합니다. 세 명령 모두
외부로 요청을 보내지 않습니다. 실제 모의투자 연결에는
[모의 키 발급과 1회 조회 절차](paper-smoke.md)가 필요합니다.

## 지원 범위

다음은 공식 자료와 합성 응답으로 확인한 조회 후보입니다. 실제 서버에서는
[키움 모의투자 조회 몇 건](../brokers/kiwoom-paper-reads-2026-12-22.md)과
[메리츠 조회 몇 건](../brokers/meritz-reads-2026-12-22.md#wider-live-quotes)만 확인했습니다.
다른 증권사와 계좌별 권한은 아직 검증하지 않았습니다.

| 증권사 | 실전 설정에서 구현한 조회 | 공식 모의투자 설정에서 구현한 조회 |
| --- | --- | --- |
| 한국투자 `kis` | 현재가, 호가 | 현재가, 호가 |
| 키움 `kiwoom` | 현재가, 호가, 정규장 수정 일봉 | 현재가, 호가, 정규장 수정 일봉, 잔고 |
| LS `ls` | 현재가 | REST 서버 선택 방식 미확인 |
| DB `db` | 현재가, 호가 | 공용 서버에서 키에 따른 환경 구분 미확인 |
| 토스 `toss` | 현재가, 통합 호가, 시장별 종목 목록 | 별도 모의 서버 근거 부족 |
| 메리츠 `meritz` | 현재가, 호가, 정규장 뒤 거래를 포함한 수정 일봉, 잔고 | 공식 모의투자 미제공 |

환경은 생성할 때 `paper` 또는 `live`를 반드시 선택합니다. 한 인스턴스에는
각 증권사를 한 번씩만 등록할 수 있습니다. 다른 환경의 연결이 필요하면
별도 인스턴스와 해당 환경 전용 키를 사용하세요. 모의 경로를 사용할 수 없으면
중단합니다. 다른 증권사나 실전 서버로 요청을 돌리지 않습니다.

## 모의투자 키 발급 후 SDK 사용하기

아래 함수는 **실제 모의 인증과 시세 조회를 승인한 뒤** 개인 단말에서
호출하는 예시입니다. `credentials`는 숨김 입력으로 만든 해당 증권사의
`ktradelink.Credentials` 객체입니다. 계좌번호는 필요 없습니다.
먼저 하나의 증권사로 확인하세요.

```python
from ktradelink.engine import BrokerEngine

def read_kiwoom(credentials):
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker(
            "kiwoom", credentials=credentials,
            allow_network=True, accept_unverified=True,
        )
        return engine.fetch_ticker("kiwoom", "005930")
```

`add_broker`는 요청을 보내지 않습니다. 기본값은 네트워크 차단입니다.
위 예시의 두 동의 옵션이 모두 있어야 조회 시점에 실제 인증을 시도합니다.
같은 엔진을 유지하면 토큰이 유효한 동안 재사용됩니다. 종료하면 등록된
클라이언트가 모두 닫힙니다. 종료가 서버에서 발행한 토큰을 폐기하지는 않습니다.

종료할 때는 모든 클라이언트의 새 요청을 먼저 막고 저장소를 정리합니다.
여러 증권사를 순서대로 조회하는 도중 엔진을 닫으면 결과 순서는 유지됩니다.
아직 시작하지 않은 조회는 `error.category="closed"`, `error.delivery="not_sent"`로
표시됩니다. 이미 전송을 허용한 요청은 완료될 수 있습니다.

한 클라이언트를 정리하다가 예외가 발생해도 나머지 클라이언트의 정리를
시도한 뒤 예외를 전달합니다. 중단된 정리는 같은 엔진에서 `close()`를
다시 호출해 마칠 수 있습니다. 비동기 엔진은 대기 중인 작업까지 정리하며
같은 이벤트 루프에서 `await engine.aclose()`를 다시 호출할 수 있습니다.

## 여러 증권사에서 같은 종목 조회하기

아래 함수는 두 증권사에 대한 인증과 현재가 조회를 **각각 승인한 경우**에만
사용하세요. 두 키는 별도로 준비합니다. KIS 토큰 만료 시각의 기준을 확인한 후
`datetime.timezone` 고정 오프셋을 `kis_zone`으로 전달합니다.

```python
from ktradelink.engine import BrokerEngine

def read_both(kiwoom_credentials, kis_credentials, kis_zone):
    with BrokerEngine(environment="paper", deadline_ms=10_000) as engine:
        engine.add_broker(
            "kiwoom", credentials=kiwoom_credentials,
            allow_network=True, accept_unverified=True,
        )
        engine.add_broker(
            "kis", credentials=kis_credentials, kis_expiry_timezone=kis_zone,
            allow_network=True, accept_unverified=True,
        )
        return engine.fetch_tickers("005930", brokers=("kiwoom", "kis"))
```

- 목록은 비어 있지 않은 튜플로 지정합니다. 중복·미등록·통신 미동의 증권사,
  지원하지 않는 시장이나 종목 형식은 첫 요청 전에 거절합니다.
- 명시한 순서대로 조회합니다. 응답 시각이 서로 다를 수 있습니다. 별도 요청을
  자동으로 추가하거나 실패한 조회를 재시도하지 않습니다.
- 각 `TickerResult`는 `broker`, `environment`와 함께 성공 시 `ticker`,
  실패 시 `error`를 담습니다. 예를 들어 첫 증권사가 인증을 거절하면 해당
  결과에 진단 정보가 담기고 두 번째 증권사 조회는 진행됩니다. 실패를
  0원이나 다른 증권사의 값으로 채우지 않습니다.
- 호출별 기본 제한 시간은 10초입니다. 두 증권사를 순차 조회하면 최대 대기
  예산도 각각 적용됩니다. 요청 간격이 짧으면 `RateLimitExceeded`가 발생하며
  다중 조회에서는 `error.category`가 `throttled`입니다. 프로세스나 엔진 사이에
  사용량을 공유하지 않으므로 같은 키를 여러 곳에서 동시에 사용하지 마세요.

## 다른 조회 메서드

- `fetch_order_book(broker, symbol, venue="KRX", limit=1)`은 매수·매도
  각 한 단계까지만 반환합니다. 토스에는 `venue="BROKER_COMPOSITE"`를
  명시합니다. 호가의 종목과 시장 필드는 요청에 근거할 수 있습니다.
- [키움 일봉](public-fetch-ohlcv.md)은 `fetch_ohlcv("kiwoom", symbol, since=...,
  until=..., adjustment="adjusted")`로 요청합니다. 양쪽 경계는 UTC 밀리초입니다.
  `session="extended"`를 더하면 정규장 뒤의 거래까지 포함한 일봉이고, 메리츠에서도 같은 코드로 됩니다.
- [키움 모의 잔고](guide.ko.md#12-모의-계좌-잔고)는 `fetch_balance("kiwoom")`와
  `fetch_positions("kiwoom")`로 읽습니다. `add_broker`에 `allow_account=True`가 필요합니다.
- [메리츠 실전 잔고](guide.ko.md#16-메리츠-일봉과-실전-잔고)도 같은 메서드로 읽습니다.
- [키움 모의 주문](guide.ko.md#14-모의-주문)은 `create_order`, `amend_order`, `cancel_order`로
  보내고 `fetch_open_orders`, `fetch_fills`로 확인합니다. `allow_orders=True`도 필요합니다.
- [키움과 메리츠의 분봉과 체결](guide.ko.md#13-분봉과-종목-목록)은 `fetch_minute_ohlcv("kiwoom", symbol, 5)`와
  `fetch_trades("kiwoom", symbol)`로 읽습니다. 틱봉은 `fetch_tick_ohlcv("kiwoom", symbol, 10)`이고 키움만 됩니다.
- [토스와 키움 종목 목록](market-data-controls.md)은 `load_markets("toss", market="KOSPI")`
  또는 `market="KOSDAQ"`으로 구분합니다.

DB 실전 설정의 두 확인 옵션과 메리츠 단말 정보는 [기존 단일 클라이언트
조건](six-brokers.ko.md)을 그대로 따릅니다. 단말 정보는 자동 수집하지 않습니다.
