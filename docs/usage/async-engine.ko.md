# asyncio로 여러 증권사 시세 읽기

`AsyncBrokerEngine`은 [통합 엔진](broker-engine.ko.md)의 조회 작업을 별도
스레드에서 실행합니다. 같은 이벤트 루프에서 다른 작업을 계속할 수 있습니다.
증권사별 지원 범위, 인증, 시세 형식과 호출 간격은 동기 엔진과 같습니다.
외부 연결은 기본적으로 차단됩니다. [키움 모의 잔고](guide.ko.md#12-모의-계좌-잔고)와
[메리츠 실전 잔고](guide.ko.md#16-메리츠-일봉과-실전-잔고) 조회에는 `allow_account=True`가 따로 필요합니다.
실전 주문은 [키움](guide.ko.md#17-키움-실전-잔고와-주문)과 [메리츠](guide.ko.md#메리츠-실전-주문)만, 따로 허용해야 됩니다. [실시간 체결과 호가](guide.ko.md#19-실시간-체결과-호가)는 `await engine.stream(...)`으로 받습니다.

## 키와 네트워크 없이 실행하기

아래 코드는 등록과 조회 차단, 종료 동작을 확인합니다. 예제는 Python 3.11
이상에서 추가 패키지 없이 설치된 KTradeLink를 사용합니다.

```python
import asyncio

import ktradelink as kt
from ktradelink.async_engine import AsyncBrokerEngine

async def check():
    async with AsyncBrokerEngine(environment="paper", max_concurrency=2) as engine:
        engine.add_broker("kiwoom", credentials=kt.Credentials("SYNTHETIC", "SYNTHETIC"))
        assert not engine.status("kiwoom").token_reusable
        try:
            await engine.fetch_ticker("kiwoom", "005930")
        except kt.NetworkDisabled:
            print("외부 연결 차단 확인")
    assert engine.closed and not engine.brokers

asyncio.run(check())
```

`add_broker`는 통신 없이 즉시 등록합니다. `async with` 안에서 등록하고
같은 이벤트 루프에서만 사용하세요. 한 번 닫은 엔진은 다시 열 수 없습니다.
키 발급과 모의 시세 조회는 [별도 승인 절차](paper-smoke.md)를 따릅니다.

`engine.status("kiwoom")`은 이벤트 루프에서 로컬 상태만 읽습니다. 인증이나
갱신을 시작하지 않습니다. 거래소를 확인한 종목은 동기 엔진과 같은 `Listing`을
`await engine.fetch_listing_ticker(listing)`에 전달할 수 있습니다.

동기·비동기 엔진에 [같은 요청 예산](prepaper.ko.md#여러-엔진의-요청-간격)을
`request_budget=budget`으로 넘기면 증권사·환경·요청 그룹별 전송 간격을
함께 지킵니다. 토큰 발급 도중 대기를 취소해도 전송 작업이 끝나기 전에는
같은 증권사·환경의 추가 발급이 차단됩니다. 키와 토큰은 각 엔진이 따로
보관합니다. `max_concurrency`는
각 비동기 엔진에서 동시에 실행할 수 있는 작업 수를 제한합니다.

## 동시 조회와 일괄 조회

다음 두 함수는 선택한 증권사에 대한 모의 인증과 시세 조회가 모두 승인된 후
사용하는 예시입니다. 동일한 `paper` 엔진에 키움과 한국투자를 각각 등록하고
조회 목적에 맞춰 하나만 선택합니다. KIS 만료 시각은 증권사에서 확인한
고정 오프셋이 필요합니다.

```python
import asyncio

async def independent_reads(engine):
    return await asyncio.gather(
        engine.fetch_ticker("kiwoom", "005930"),
        engine.fetch_order_book("kis", "005930", limit=1),
    )

async def ordered_quotes(engine):
    return await engine.fetch_tickers("005930", brokers=("kiwoom", "kis"))
```

- 첫 함수는 독립적인 두 작업을 제출합니다. 반환값은 순서대로 `Ticker`와
  `OrderBook`입니다. 한 작업의 예외가 다른 작업의 전송을 취소하지는 않습니다.
- 두 번째 함수는 작업 한 개로 목록 전체를 먼저 검증하고 명시한 순서대로
  조회합니다. 결과는 증권사별 `TickerResult` 튜플입니다. 두 시세의 관측
  시점이 같다고 가정하지 마세요.
- `await engine.fetch_ohlcv(...)`와 `await engine.load_markets(...)`도
  [동기 엔진의 조회 조건](broker-engine.ko.md)을 따릅니다.
- 키움 주문도 같은 이름으로 `await`합니다. **코루틴을 취소해도 주문은 취소되지
  않습니다.** 타임아웃이나 취소 뒤에는 `fetch_open_orders`와 `fetch_fills`로 확인하세요.

## 동시 작업 한도와 취소

- 한 엔진의 `max_concurrency`는 1~6의 정수이며 기본값은 6입니다. 한도에
  도달하면 대기열에 쌓지 않고 `RateLimitExceeded("async_read_capacity")`로
  거절합니다. 증권사별 요청 간격 제한과 별개입니다.
- `deadline_ms`의 기본값은 10초입니다. 인증과 데이터 요청에 한 번의 조회
  예산을 공유하며 일괄 조회에서는 각 증권사마다 별도 예산을 사용합니다.
- 대기 중인 코루틴을 취소해도 이미 시작한 동기 작업은 계속될 수 있습니다.
  일괄 호출도 남은 증권사까지 조회할 수 있습니다. 작업이 끝날 때까지
  동시 작업 한도를 차지합니다. 전송 여부를 추측해 재시도하지 마세요.
- `async with`를 벗어나거나 `await engine.aclose()`를 호출하면 새 요청을
  차단하고 클라이언트를 닫은 뒤 진행 중인 SDK 작업이 끝날 때까지 기다립니다.
  열려 있는 실시간 시세는 최대 5초까지 기다리며, 그동안 이벤트 루프는 멈추지 않습니다.
  이때의 취소는 정리가 끝난 뒤 전달되므로 외부 타임아웃보다 늦어질 수 있습니다.
- 작업 스레드의 SDK 오류는 종류와 요청 단계, 전송 상태를 유지합니다.
  허용 목록 밖의 오류 문구와 상세 내용은 전달하지 않습니다. 예기치 않은
  작업 오류의 전송 상태는 `UNKNOWN`입니다.

## 비동기 오류 확인

`diagnose(error)`에서 오류 코드와 전송 상태를 함께 확인하세요.
`recovery_hint`는 점검할 항목을 알려 주며 요청을 재시도하지 않습니다.

| 상황 | 오류와 전송 상태 | 확인할 사항 |
| --- | --- | --- |
| 동시 작업 한도를 초과함 | `async_read_capacity` · `NOT_SENT` | `check_async_capacity`는 해당 엔진에서 실행 중인 작업 수와 한도를 확인하라는 뜻입니다. |
| 엔진 진입 중 작업 풀을 만들지 못함 | `async_worker_unavailable` · `NOT_SENT` | `check_worker_pool`에 따라 로컬 스레드 생성 환경을 확인하세요. 이 엔진은 닫힙니다. |
| 작업 제출이나 완료 알림 등록 중 실패함 | `async_worker_unavailable` · `UNKNOWN` | 엔진이 닫힙니다. 전송 여부를 추정하지 마세요. |
| 동기 작업에서 예기치 않은 오류가 발생함 | `async_read_failed` · `UNKNOWN` | `verify_delivery_before_retry`에 따라 먼저 처리 여부를 확인하세요. |

새 작업을 제출하지 못해 엔진이 닫히면, 앞서 접수됐지만 아직 실행되지 않은
조회는 `ClientClosed`와 `NOT_SENT`를 받습니다. 이미 실행 중이던 조회는
완료될 수 있습니다. 호출자가 대기를 취소하면 `asyncio.CancelledError`가
전달됩니다. 동기 작업 내부에서 같은 예외가 발생한 경우에는 호출자를
취소하지 않고 `async_read_failed`로 보고합니다.
