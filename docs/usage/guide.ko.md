# KTradeLink 사용 가이드

내 Python 코드에서 KTradeLink로 시세를 읽고 모의 주문을 내는 방법을 처음부터 순서대로 설명합니다.
15장부터 17장까지를 뺀 예제는 모두 **키움증권 모의투자** 기준입니다.

- [1. 지금 할 수 있는 것](#1-지금-할-수-있는-것)
- [2. 설치](#2-설치)
- [3. 키 준비](#3-키-준비)
- [4. 연결하기](#4-연결하기)
- [5. 현재가](#5-현재가)
- [6. 호가](#6-호가)
- [7. 일봉](#7-일봉)
- [8. 간단한 알고리즘](#8-간단한-알고리즘)
- [9. 오류 처리](#9-오류-처리)
- [10. 데이터를 쓸 때 알아둘 점](#10-데이터를-쓸-때-알아둘-점)
- [11. 안전하게 쓰기](#11-안전하게-쓰기)
- [12. 모의 계좌 잔고](#12-모의-계좌-잔고)
- [13. 분봉과 종목 목록](#13-분봉과-종목-목록)
- [14. 모의 주문](#14-모의-주문)
- [15. 메리츠 실전 시세](#15-메리츠-실전-시세)
- [16. 메리츠 일봉과 실전 잔고](#16-메리츠-일봉과-실전-잔고)
- [17. 키움 실전 잔고와 주문](#17-키움-실전-잔고와-주문)
- [18. 미국 주식 시세](#18-미국-주식-시세)
- [19. 실시간 체결과 호가](#19-실시간-체결과-호가)

## 1. 지금 할 수 있는 것

아직 개발 초기 단계(pre-alpha)입니다. 시세 조회와 키움 모의 계좌의
[잔고 조회](#12-모의-계좌-잔고), [주문](#14-모의-주문)이 됩니다. 실전 계좌는
[메리츠 잔고](#16-메리츠-일봉과-실전-잔고)를 읽을 수 있고, [키움](#17-키움-실전-잔고와-주문)과 [메리츠](#메리츠-실전-주문)의 주문까지
구현했습니다. 실전 주문은 메리츠의 미국 주식 1주 주문과 취소만 실제 계좌에서 확인했습니다. 키움과 메리츠의 [실시간 체결과 호가](#19-실시간-체결과-호가)도 받습니다.

표는 국내 주식 기준입니다. 미국 주식은 [현재가, 호가, 일봉](#18-미국-주식-시세)이 되고, 키움과 메리츠만 실제 서버에서 확인했습니다.
미국 주식 [주문](#미국-모의-주문과-잔고)은 키움 모의투자에서 한 종목 1주로 확인했습니다. [메리츠 주문](#메리츠-실전-주문)은 실제 계좌에서 1주 주문과 취소만 확인했습니다. 미국 주식 잔고는 키움 모의투자와
[메리츠](#메리츠-미국-잔고)에서 읽습니다.

| 증권사 | 모의투자 | 실전 |
| --- | --- | --- |
| 키움 `kiwoom` | 현재가, 호가, 일봉, 분봉, 틱봉, 체결 목록, 종목 목록, 잔고, 주문 | 현재가, 호가, 일봉, 분봉, 틱봉, 체결 목록, 종목 목록, 잔고, 주문 |
| 한국투자 `kis` | 현재가, 호가 | 현재가, 호가 |
| LS `ls` | 없음 | 현재가 |
| DB `db` | 없음 | 현재가, 호가 |
| 토스 `toss` | 없음 | 현재가, 통합 호가, 종목 목록 |
| 메리츠 `meritz` | 없음 | 현재가, 호가, 일봉, 분봉, 체결 목록, 잔고, 미체결·체결 조회, 지정가 주문 |

표는 코드가 구현된 범위입니다. 실제 서버에서 확인한 것은
[키움 조회 일부와 모의 주문](../brokers/kiwoom-paper-reads-2026-12-22.md),
[메리츠 조회 일부](../brokers/meritz-reads-2026-12-22.md#wider-live-quotes)뿐입니다.
나머지는 공식 자료와 가짜 응답으로만 검사했습니다.

## 2. 설치

Python 3.11 이상이 필요합니다. 먼저 가상환경을 만듭니다.

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

macOS, Linux:

```bash
python -m venv .venv
source .venv/bin/activate
```

그다음은 모든 환경에서 같습니다.

```bash
python -m pip install ktradelink
```

잘 설치됐는지 확인합니다. 증권사에는 아무것도 보내지 않습니다. 버전이 나오면 끝입니다.

```bash
python -c "import ktradelink, _ktradelink_native; print(ktradelink.__version__)"
```

- **됩니다:** 일반 Python(CPython) 3.11 이상. Windows x86-64, macOS(Intel, Apple), Linux x86-64와 ARM64(glibc 2.17 이상).
- **안 됩니다:** Alpine 같은 musl Linux, Windows ARM용 Python, 32비트, PyPy, free-threaded Python(`3.13t`). `No matching distribution found`가 나오면 이런 환경이거나 Python이
  3.11보다 낮은 것입니다. 아래처럼 소스에서 설치해 보세요. 이 환경들은 시험하지 않았습니다.
- **시험 버전이라 사용법이 바뀔 수 있습니다.** 프로그램에 쓸 때는 `ktradelink==0.1.0a1`처럼 버전을 고정하고, 올리기 전에 [변경 기록](../../CHANGELOG.md)을 보세요.

### 소스에서 설치

아직 배포하지 않은 최신 코드를 쓰거나 개발할 때만 필요합니다. [rustup](https://rustup.rs/)과 C 빌드 도구도 있어야 합니다.
저장소를 받은 폴더에서, 위처럼 가상환경을 만든 뒤 실행하세요.

```bash
python -m pip install -e ".[dev]" "maturin==1.16.0"
python -m maturin develop --locked --release --manifest-path bindings/python/Cargo.toml
python tools/paper_smoke.py --broker kiwoom
```

마지막 명령은 증권사에 아무것도 보내지 않습니다. `route=ok decoder=ok sent=no`가
나오면 준비가 끝난 것입니다. 코드를 새로 받은 뒤 `native_decoder_unavailable`이
나오면 `maturin` 명령을 다시 실행하세요.

## 3. 키 준비

[모의투자 키 신청 방법](paper-smoke.md#2-공식-모의투자-키-신청)을 따라 **모의투자용**
App Key와 Secret을 받습니다. 실전용 키로는 모의 서버에 연결할 수 없습니다.

내려받은 두 파일은 저장소 **밖**에 두세요. 이 가이드는 아래 위치를 씁니다.

```text
내 홈 폴더/.ktradelink/kiwoom-paper/
    계좌번호_appkey.txt
    계좌번호_secretkey.txt
```

[소스에서 설치](#소스에서-설치)했다면 점검 도구로 연결을 먼저 한 번 확인할 수 있습니다. `pip`로 설치했다면 이 도구가 없으니
[5장의 현재가](#5-현재가)로 확인하세요. 확인 문구와
계좌번호 끝자리를 묻는 것은 이 도구뿐입니다. 직접 만든 코드에서는 묻지 않습니다.

```powershell
python tools/paper_smoke.py --broker kiwoom --send-paper --show-price --key-dir "$HOME\.ktradelink\kiwoom-paper"
```

## 4. 연결하기

처음에 **증권사**와 **환경**을 한 번 선언합니다. 그 뒤로는 증권사 이름을 다시 넣지 않습니다.
`"1234"` 자리에 본인 모의 계좌번호의 끝 4자리를 넣으세요. 계좌가 하나뿐이면 `account`를 빼도 됩니다.

```python
import ktradelink as kt

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    print(broker.broker, broker.environment)
```

| 선언 | 키를 읽는 폴더 | 할 수 있는 것 |
| --- | --- | --- |
| `kt.open_broker("kiwoom", "paper")` | `.ktradelink/kiwoom-paper` | 모의투자 시세, 잔고, 모의 주문 |
| `kt.open_broker("kiwoom", "live")` | `.ktradelink/kiwoom-live` | 실전 시세, 실전 잔고, [따로 허용한 실전 주문](#17-키움-실전-잔고와-주문) |
| `kt.open_broker("meritz", "live")` | `.ktradelink/meritz-live` 또는 `.ktradelink/meritz` | 실전 시세, 실전 잔고 |

- **모의(`"paper"`)와 실전(`"live"`)은 꼭 직접 적어야 합니다.** 기본값이 없고, 모의투자가 안 된다고
  실전 서버로 넘어가지 않습니다.
- KTradeLink는 키가 모의용인지 실전용인지 알 수 없습니다. 폴더에 넣을 때 확인하세요.
- 선언만으로는 아무것도 보내지 않습니다. 첫 조회 때 토큰을 자동으로 발급받고 유효한 동안 다시 씁니다.
  조회할 때마다 선언하지 말고 **한 번 열어서 계속** 쓰세요.
- 이 선언은 실제 통신과, 아직 검증 중인 기능을 쓰는 것에 동의한다는 뜻입니다. 잔고 조회와 모의 주문은
  `allow_account=True`, `allow_orders=True`를 따로 넣어야 합니다. 실전 주문은 하나를 더 넣어야 합니다.
- `with`를 벗어나면 연결이 닫히고 메모리의 키와 토큰 참조를 버립니다.
- 다른 폴더를 쓰려면 `key_dir="폴더 경로"`를 넣으세요.

키를 찾지 못하면 아무것도 보내지 않고 `InvalidParameter`를 냅니다. 계좌번호와 폴더 경로는 오류에 나오지 않습니다.

| 오류 | 확인할 것 |
| --- | --- |
| `key_folder_unavailable` | 폴더 이름과 위치 |
| `key_folder_ambiguous` | 메리츠 폴더가 두 개인지 |
| `key_folder_unsafe` | 바로 가기나 링크가 아니라 직접 만든 폴더인지 |
| `key_account_not_selected` | 끝자리에 맞는 계좌가 하나뿐인지. 둘 이상이면 숫자를 더 길게 넣습니다 |
| `key_pair_missing` | `_appkey.txt`와 `_secretkey.txt`가 하나씩 있는지 |
| `key_file_unsafe` | 바로 가기나 링크가 아니라 직접 옮겨 넣은 파일인지 |
| `key_file_unreadable` | 파일이 비어 있거나 키가 아닌 내용이 있는지 |
| `credentials_for_another_connection` | `load_credentials`에 적은 증권사와 환경이 연결할 때와 같은지 |

## 5. 현재가

```python
import ktradelink as kt

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    ticker = broker.fetch_ticker("005930")
    print("현재가", ticker.last)
    print("시가", ticker.open, "고가", ticker.high, "저가", ticker.low)
    print("거래량", ticker.volume)
```

종목은 `005930`처럼 여섯 자리로 씁니다. 가격은 소수 오차가 없는 `Decimal`이고
거래량은 정수입니다. 증권사가 주지 않은 값은 0이 아니라 `None`입니다.

**장이 끝난 뒤의 `last`는 종가가 아닐 수 있습니다.** 정규장이 끝난 뒤의 거래가 들어가기 때문입니다.
2026년 12월 22일 저녁에 확인했을 때 키움과 메리츠 모두 `last`와 `low`가 정규장 일봉의 종가, 저가와
달랐습니다. 종가가 필요하면 [키움 일봉](#7-일봉)을 쓰세요.

여러 종목은 차례로 조회합니다. 너무 빠르게 부르면 `RateLimitExceeded`가 나므로
사이에 조금 쉬세요.

```python
import time

import ktradelink as kt

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    for symbol in ("005930", "000660", "069500"):
        ticker = broker.fetch_ticker(symbol)
        print(symbol, ticker.last)
        time.sleep(0.5)
```

**시장 고르기**

키움과 메리츠에서는 `venue`로 어느 시장의 값을 받을지 고릅니다. [호가](#6-호가)도 같습니다.

```text
broker.fetch_ticker("005930")                              # KRX
broker.fetch_ticker("005930", venue="NXT")                 # NXT
broker.fetch_ticker("005930", venue="BROKER_COMPOSITE")    # 통합
broker.fetch_order_book("005930", venue="NXT")             # 호가도 같음
```

- 넣지 않으면 KRX입니다. `"BROKER_COMPOSITE"`는 KRX와 NXT를 증권사가 합친 값입니다.
- NXT에서 거래되지 않는 종목을 `"NXT"`로 조회하면 `ResponseSchemaError`가 납니다. 없는 종목일 때와 같은 오류입니다.
- **메리츠는 그날 NXT 거래가 없는 종목에도 가격을 줄 때가 있습니다.** 이때 `volume`은 0입니다. 확인한 종목은 카카오(`035720`)이고, 키움은 오류였습니다.
- 메리츠의 KRX 거래량은 키움보다 적을 때가 있습니다. NXT와 통합 거래량은 비교한 종목에서 모두 같았습니다.

## 6. 호가

```python
import ktradelink as kt

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    book = broker.fetch_order_book("005930")
    if book.asks and book.bids:
        print("가장 싼 매도", book.asks[0].price, book.asks[0].quantity)
        print("가장 비싼 매수", book.bids[0].price, book.bids[0].quantity)
```

`asks`(매도)는 싼 순서, `bids`(매수)는 비싼 순서이고 각각 최대 10단계입니다.
상한가나 하한가처럼 한쪽 호가가 없으면 빈 목록일 수 있으니 예제처럼 먼저 확인하세요.

**메리츠의 통합 호가는 장이 끝난 뒤에 주의하세요.** `venue="BROKER_COMPOSITE"`로 받으면 장중에는 키움처럼 KRX와 NXT를 더한 잔량이 옵니다.
두 시장이 모두 닫힌 밤에는 KRX만의 잔량이 왔습니다. 언제 바뀌는지는 모릅니다. 밤에 NXT 잔량까지 보려면 `"KRX"`와 `"NXT"`를 따로 조회하세요.
값은 받은 그대로 돌려주고, 이 호가의 `scope_description`에 이 차이를 적어 둡니다. 비교 기록은 [장중](../brokers/market-hours-2026-12-24.md)과
[밤](../brokers/quote-markets-2026-12-23.md)에 있습니다.

## 7. 일봉

기간은 한국 시간 자정을 밀리초로 바꿔서 넣습니다. `since`는 포함하고
`until`은 포함하지 않습니다. 모두 수정주가입니다. 일봉은 두 가지이고 `session`으로 고릅니다.

| `session` | 들어 있는 거래 | 키움 | 메리츠 |
| --- | --- | --- | --- |
| `"extended"` | 정규장과 그 뒤의 거래 | 됨 | 됨 |
| `"regular"` (넣지 않았을 때) | 정규장만 | 됨 | 안 됨 |

**두 증권사에서 같은 코드를 쓰려면 `session="extended"`를 넣으세요.** 아래는 키움의 정규장 일봉입니다.

```python
from datetime import datetime, timedelta, timezone

import ktradelink as kt

KST = timezone(timedelta(hours=9))


def midnight(days_ago):
    today = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((today - timedelta(days=days_ago)).timestamp() * 1000)


with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    candles = broker.fetch_ohlcv(
        "005930", "1d",
        since=midnight(14), until=midnight(0),   # 오늘은 빼고 최근 2주
        adjustment="adjusted",
    )
    for candle in candles:
        print(candle.session_date, candle.open, candle.high, candle.low,
              candle.close, candle.volume)
```

- 결과는 오래된 날짜부터 나옵니다. 알려진 휴장일은 자동으로 건너뜁니다.
- `until=midnight(-1)`로 바꾸면 오늘도 들어갑니다. 장중에는 오늘 값이 계속 바뀝니다.
- 필요한 날짜가 하나라도 없으면 일부만 주지 않고 `IncompleteMarketData`를 냅니다.
- 정규장 뒤의 거래 때문에 두 일봉은 종가와 거래량이 다른 날이 많습니다. 한 계산에 섞어 쓰지 마세요.

**시장 고르기**

`session="extended"`와 함께 `venue`를 넣으면 시장을 고를 수 있습니다. 키움과 메리츠에서 같은 코드로 됩니다.

| `venue` | 받는 일봉 |
| --- | --- |
| `"KRX"` (넣지 않았을 때) | KRX만 |
| `"NXT"` | NXT만 |
| `"BROKER_COMPOSITE"` | KRX와 NXT를 증권사가 합친 값 |

- **NXT는 빠진 날이 있어도 오류를 내지 않습니다.** NXT에서 거래되지 않는 종목이나 날이 있기 때문입니다.
- NXT에서 거래되지 않는 종목이면 키움은 빈 결과를 주고, 메리츠는 `IGW50002` 코드로 거절해 `BrokerRejected` 오류가 납니다.
- `session="regular"`는 KRX만 됩니다.
- [분봉, 틱봉, 체결](#13-분봉과-종목-목록)도 같은 `venue`로 고릅니다. [현재가와 호가](#6-호가), [실시간 시세](#nxt와-통합-실시간)도 마찬가지입니다.
- **메리츠의 KRX 거래량은 일부가 빠진 날이 있습니다.** 삼성전자는 2026년 9월 16일부터 10월 8일까지와 비교한 당일에 키움보다
  적었고, 통합 거래량은 모든 날이 같았습니다. 비교한 다른 종목도 비슷한 기간에 KRX 거래량이 달랐습니다. 값은 받은 그대로 돌려줍니다. 자세한 비교는 [기록](../brokers/daily-sessions-2026-12-23.md)에 있습니다.

자세한 규칙은 [일봉 문서](public-fetch-ohlcv.md)에 있습니다.

## 8. 간단한 알고리즘

최근 5일 평균과 20일 평균을 비교해 신호만 출력합니다. **사용법을 보여 주는
예시이며 투자 조언이 아닙니다.** 주문은 내지 않습니다.

```python
from datetime import datetime, timedelta, timezone

import ktradelink as kt

KST = timezone(timedelta(hours=9))
today = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)


def average(values):
    return sum(values) / len(values)


with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    candles = broker.fetch_ohlcv(
        "005930", "1d",
        since=int((today - timedelta(days=60)).timestamp() * 1000),
        until=int(today.timestamp() * 1000),     # 끝난 날만 사용
        adjustment="adjusted",
    )
    closes = [candle.close for candle in candles]
    if len(closes) < 20:
        print("데이터 부족")
    elif average(closes[-5:]) > average(closes[-20:]):
        print("단기 상승")
    else:
        print("단기 하락 또는 보합")
```

## 9. 오류 처리

KTradeLink의 오류는 모두 `kt.KTradeLinkError`로 잡을 수 있습니다. 오류에는 키, 토큰,
증권사 응답 원문이 들어가지 않습니다.

```python
import ktradelink as kt
from ktradelink.diagnostics import diagnose, recovery_hint

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    try:
        print(broker.fetch_ticker("005930").last)
    except kt.RateLimitExceeded:
        print("요청이 너무 잦습니다. 쉬었다가 다시 하세요.")
    except kt.KTradeLinkError as error:
        report = diagnose(error)
        print("실패", report.category, report.code, recovery_hint(report))
```

| 오류 | 흔한 원인 | 할 일 |
| --- | --- | --- |
| `AuthenticationError` | 키가 틀림, 모의와 실전 키가 바뀜 | 키와 환경 확인 |
| `PermissionDenied` | 등록하지 않은 IP에서 접속 | 증권사에 등록한 공인 IP 확인 |
| `RateLimitExceeded` | 요청이 너무 잦음 | 간격을 늘림 |
| `ResponseSchemaError` | 응답을 믿을 수 없음, 없는 종목 | 종목코드와 [10번](#10-데이터를-쓸-때-알아둘-점) 확인 |
| `OrderOutcomeUnknown` | 주문을 보냈지만 접수됐는지 모름 | **다시 보내지 말고** [14번](#14-모의-주문)대로 확인 |
| `BrokerRejected` | 증권사가 거절함 | `error.detail`의 코드 확인 |
| `IncompleteAccountData` | 보유 종목이나 주문이 한 페이지를 넘음 | 이 버전에서는 조회할 수 없음 |
| `IncompleteMarketData` | 요청한 기간의 일봉이 다 오지 않음 | 거래정지, 상장일, 기간 확인 |
| `TransportError` | 인터넷 연결 문제, 시간 초과 | 연결 확인 |

키나 IP가 잘못되면 대개 `code`에 원인이 나오지만, `token_response_invalid_or_unverified`로만 나올 수도
있습니다. 이때는 키, 환경, 등록한 IP를 차례로 확인하세요. [점검 도구](paper-smoke.md)를
한 번 실행하면 `native=2[8030]`처럼 증권사 코드까지 볼 수 있습니다.

실패한 요청을 자동으로 다시 보내지 않습니다. 코드에서 다시 조회하려면 횟수를
제한하고 사이에 충분히 쉬세요. `AuthenticationError`가 나면 반복하지 말고 멈추세요.

## 10. 데이터를 쓸 때 알아둘 점

### 거래량이 아주 많은 종목은 과거 일봉 거래량이 실제와 다를 수 있습니다

키움이 보낸 거래량이 정확히 **4,294,967,295**이면 실제 거래량은 더 많을 수 있습니다.
32비트로 저장할 수 있는 가장 큰 수(2³² − 1)라서 그 숫자에서 잘렸을 가능성이 큽니다.
키움 API 문서에는 설명이 없지만, [키움 공식 플러그인](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L59-L78)은
이 값 이상을 잘린 값으로 표시합니다.

2026년 12월 22일에 KODEX 200선물인버스2X(`252670`) 일봉을 조회한 결과입니다.

- 응답에 담긴 600일 중 108일이 이 값이었고, 가장 최근은 2026년 9월 11일입니다.
  증권사 차트와 비교해 잘린 것으로 확인한 날은 9월 11일 하루입니다.
- 확인한 12월 17, 18, 21, 22일은 이 값보다 큰 거래량이 나왔습니다.
- 12월 22일은 현재가 조회의 거래량도 이 값보다 컸습니다.

KTradeLink는 이 숫자도 **받은 그대로** 돌려줍니다. 실제 거래량은 이 API로 알 수
없으니, 거래량을 쓰는 계산에서 이런 날을 뺄지는 직접 정하세요. 빼려면
`candle.volume != 4_294_967_295`인 날만 남기면 됩니다.

### 그 밖의 특징

- **가격의 부호:** 키움은 가격 앞에 `+`나 `-`를 붙여 보냅니다. 가격이 음수라는
  뜻이 아니므로 KTradeLink가 떼고 돌려줍니다.
- **없는 종목:** 키움은 없는 종목에도 오류 대신 성공 코드와 빈 값을 보낼 수
  있습니다. KTradeLink는 0원으로 바꾸지 않고 `ResponseSchemaError`를 냅니다.
- **오늘 일봉:** 장중에는 확정된 값이 아닙니다. 과거와 비교하는 계산에서는
  빼는 것이 안전합니다.
- **호가 단위에 맞지 않는 가격:** 현재가가 매수와 매도 호가의 가운데 값으로
  나올 때가 있습니다. 중간가 체결로 보이지만 확인된 것은 아닙니다.
- **시각:** 키움 시세의 `timestamp`는 비어 있습니다(일봉은 날짜 표시용 값).
  가격이 몇 시 몇 분 것인지 필요하면 조회한 시각을 직접 기록하세요.
- **수정주가:** 액면분할 등이 있으면 과거 가격이 나중에 달라질 수 있습니다.
  저장해 둔 일봉과 새로 받은 일봉을 섞지 마세요.

## 11. 안전하게 쓰기

- 키 파일을 저장소에 넣거나 채팅, 이슈, 화면 캡처로 공유하지 마세요.
  키움 키 파일은 이름에 계좌번호가 들어 있습니다.
- 모의투자용과 실전용 키를 다른 폴더에 두세요.
- 같은 키를 여러 프로그램에서 동시에 쓰지 마세요. 요청 간격은 프로그램끼리
  공유되지 않습니다.
- 받은 시세를 다시 배포하기 전에 증권사 약관을 확인하세요.

## 12. 모의 계좌 잔고

키움 **모의 계좌**의 돈과 보유 종목을 읽습니다. 실제 모의 서버에서 조회가 되는 것은 확인했지만,
금액은 증권사 화면과 비교하지 않았고 보유 종목이 있는 계좌로는 시험하지 못했습니다.
`allow_account=True`를 직접 넣어야 합니다. 실전 계좌는 [17장](#17-키움-실전-잔고와-주문)을 보세요.

```python
import time

import ktradelink as kt

with kt.open_broker("kiwoom", "paper", account="1234", allow_account=True) as broker:
    cash = broker.fetch_balance()
    print("예수금", cash.deposit, "D+2", cash.deposit_d2)
    print("주문가능", cash.orderable_amount, "출금가능", cash.withdrawable_amount)

    time.sleep(0.5)
    for position in broker.fetch_positions():
        print(position.symbol, position.name, position.quantity, "주")
        print("  매도 가능", position.sellable_quantity)
        print("  매입가", position.average_price, "현재가", position.last)
        print("  평가손익", position.profit, "수익률(%)", position.profit_rate)
```

- 계좌번호는 넣지 않습니다. 키움은 키를 발급한 계좌를 조회합니다.
- 금액과 수량은 키움이 보낸 값 그대로입니다. 보내지 않은 값은 0이 아니라 `None`입니다.
  다만 예수금, 종목코드, 보유 수량이 없으면 `ResponseSchemaError`를 냅니다.
- 팔 수 있는 수량은 `quantity`가 아니라 `sellable_quantity`입니다.
- `broker_symbol`은 키움이 보낸 원래 코드(`A005930`)이고, `symbol`은 시세 조회와 주문에 쓰는
  여섯 자리 코드입니다. `0101N0`처럼 영문이 섞인 코드도 있습니다. 모르는 형식이면 `symbol`이 `None`입니다.
- 같은 종목이 여러 줄로 올 수 있습니다. 합치지 않고 받은 대로 줍니다.
- 보유 종목이 많아 다음 페이지가 있으면 일부만 주지 않고 `IncompleteAccountData`를 냅니다.
- 객체를 통째로 `print`하면 금액이 보이지 않습니다. 로그에 실수로 남는 것을 막기 위해서이며,
  필요한 값은 예제처럼 하나씩 꺼내 쓰세요.

## 13. 분봉과 종목 목록

```python
import time
from datetime import datetime, timedelta, timezone

import ktradelink as kt

KST = timezone(timedelta(hours=9))

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    for bar in broker.fetch_minute_ohlcv("005930", 5, limit=3):
        start = datetime.fromtimestamp(bar.timestamp / 1000, KST)
        print(f"{start:%m-%d %H:%M}", bar.open, bar.high, bar.low, bar.close, bar.volume)

    time.sleep(0.5)
    for trade in broker.fetch_trades("005930", limit=3):
        print(trade.time, trade.price, trade.volume)

    time.sleep(0.5)
    markets = broker.load_markets(market="KOSPI")
    print("ETF", sum(row.security_type == "ETF" for row in markets), "개")
```

**시장 고르기**

분봉, 틱봉, 체결에 `venue`를 넣으면 시장을 고를 수 있습니다. 키움과 메리츠에서 같은 코드로 됩니다.

```text
broker.fetch_minute_ohlcv("005930", 5, venue="NXT")
broker.fetch_trades("005930", venue="BROKER_COMPOSITE")
```

- 넣지 않으면 KRX이고, `"NXT"`는 NXT만, `"BROKER_COMPOSITE"`는 KRX와 NXT를 증권사가 합친 값입니다.
- NXT에서 거래되지 않는 종목이면 `"NXT"`는 오류 없이 빈 결과를 줍니다. 메리츠는 종목 코드가 틀려도 똑같이 빈 결과가 옵니다.

**분봉**
- 키움과 메리츠에서 됩니다. 가장 최근 한 페이지를 오래된 순서로 줍니다.

  | | 간격(분) | 한 번에 | 과거 날짜 |
  | --- | --- | --- | --- |
  | 키움 | 1, 3, 5, 10, 15, 30, 45, 60 | 900개(확인했을 때) | `until_date="2026-12-18"`처럼 마지막 날짜를 지정 |
  | 메리츠 | 1, 3, 5, 10, 15, 30, 60 | 40개 | 안 됨 |

- `timestamp`는 봉이 **시작한 시각**입니다. 메리츠는 끝나는 시각을 보내므로 KTradeLink가 맞춰 줍니다.
- 정규장이 끝난 뒤의 거래도 들어 있습니다. 그래서 분봉 거래량의 합은 일봉 거래량과 다릅니다.
  필요하면 09:00부터 15:30까지만 골라 쓰세요.
- 정규장 거래량을 계산할 때는 1분봉이나 5분봉을 쓰세요. 60분봉은 15시 봉에 정규장 뒤의 거래가 섞이는
  것으로 보입니다. 2026년 12월 21일 삼성전자로 비교했을 때 1분봉과 5분봉의 합은 일봉 거래량과 같았고,
  60분봉은 달랐습니다.
- 거래가 없던 시간의 봉은 빠져 있습니다. 가장 최근 봉은 아직 끝나지 않았을 수 있습니다.
- **키움과 메리츠의 국내 분봉은 거래량이 조금씩 다릅니다.** 분이 바뀌는 1초의 체결을 넣는 자리가 다르기 때문입니다.
  09:05에 시작하는 1분봉이라면 키움은 09:05:00~09:05:59, 메리츠는 09:05:01~09:06:00의 체결을 담습니다. 2026년 12월 23일
  네 종목의 1분봉 33개가 모두 그랬습니다. 그래서 시가와 종가도 다를 수 있습니다. 두 증권사의 봉을 섞어 쓰지 마세요.

**체결 목록**

`broker.fetch_trades("005930")`은 체결을 한 건씩, 오래된 것부터 줍니다. 키움과 메리츠에서 같은 코드로 됩니다.

| | 한 번에 | 체결 방향 표시 |
| --- | --- | --- |
| 키움 | 국내 100건, 미국 50건(확인했을 때) | `side_code`에 `"+"`나 `"-"` |
| 메리츠 | 40건 | 없음 |

- `price`는 체결가, `volume`은 그 체결의 수량, `cumulative_volume`은 그때까지의 하루 누적거래량입니다. 미국은 누적거래량이 없습니다.
- **날짜가 없습니다.** 두 증권사 모두 시각만 보내므로 `time`에 `"15:19:59"`처럼 거래소가 있는 곳의 시간만 들어 있습니다.
- `executed_on`은 체결된 시장입니다. 통합으로 조회하면 체결마다 `"KRX"`나 `"NXT"`가 들어 있고, 증권사가 어느 시장인지 알려 주지 않은 체결은
  `None`입니다. 한 시장만 조회했는데 표시가 없으면 요청한 시장으로 채웁니다.
- 키움의 `side_code`는 거래량 앞에 붙은 부호입니다. 키움이 [실시간 체결](#19-실시간-체결과-호가)에서는 `+`를 매수, `-`를 매도로 설명하지만,
  이 목록의 문서에는 설명이 없어서 받은 그대로 둡니다.
- 같은 시각의 체결이 많습니다. 시각으로 다시 정렬하지 말고 받은 순서를 그대로 쓰세요.
- **거래가 많은 종목은 몇 초 분량만 옵니다.** 계속 받으려면 [실시간 체결](#19-실시간-체결과-호가)을 쓰세요.
- 2026년 12월 23일 장이 끝난 뒤 비교했을 때 메리츠의 체결은 키움에도 같은 시각, 가격, 수량으로 있었습니다. 다만
  KODEX 200을 통합으로 조회했을 때 메리츠에는 15시 30분 뒤의 체결이 없었습니다. 자세한 비교는 [기록](../brokers/trade-lists-2026-12-23.md)에 있습니다.

**틱봉 (키움만)**

정해진 **체결 횟수**마다 봉 하나를 만든 것입니다. `broker.fetch_tick_ohlcv("005930", 10)`은 10번 체결될 때마다 봉이 하나씩 생깁니다.

- 한 봉의 체결 수는 1, 3, 5, 10, 30 중에서 고르고, 한 번에 900개(확인했을 때)가 옵니다.
- 메리츠에는 틱봉이 없어 `tick_route_not_enabled` 오류가 납니다. 위의 체결 목록을 쓰세요.
- `time`과 `timestamp`는 그 봉의 **첫 체결 시각**으로 보입니다.
- 같은 시각의 봉이 여러 개일 수 있습니다. 시각으로 다시 정렬하지 말고 받은 순서를 그대로 쓰세요.
- 거래가 많은 종목은 한 번에 받는 범위가 짧습니다. 삼성전자는 1틱 900개가 약 2분이었습니다.
- 가장 최근 봉은 체결 수가 아직 다 차지 않았을 수 있습니다.
- 키움 틱봉을 1초도 안 되어 이어서 부르면 요청 제한(`http_rate_limited`)에 걸릴 수 있습니다. 1.5초쯤 간격을 두세요.

**종목 목록**
- `market`은 `KOSPI`나 `KOSDAQ`입니다. 한 번 받으면 24시간 동안 다시 요청하지 않습니다.
- 키움은 보통주와 우선주를 구분해 주지 않습니다. 이런 종목의 `security_type`은 `None`이고,
  키움이 붙인 구분은 `type_label`에 있습니다.
- 확인했을 때 `KOSDAQ`은 모든 종목의 `security_type`이 `None`이었습니다. 종류로 고르는 것은 `KOSPI`에서만 됩니다.

## 14. 모의 주문

키움 **모의 계좌**에 주문을 냅니다. 실제 모의 서버에서 삼성전자 1주로
[매수, 매도, 정정, 취소와 체결을 확인](../brokers/kiwoom-paper-reads-2026-12-22.md#krx-orders-2026-12-23)했습니다.
일부만 체결되는 경우와 여러 주 주문은 아직 확인하지 않았습니다.
`allow_account=True`와 `allow_orders=True`를 둘 다 넣어야 합니다. 이 설정만으로는 실전 주문이 나가지 않습니다.

아래 예제는 가장 높은 매수 호가에 1주를 주문하고, 남아 있으면 취소합니다.

```python
import time

import ktradelink as kt

SYMBOL = "005930"
QUANTITY = 1

with kt.open_broker(
    "kiwoom", "paper", account="1234", allow_account=True, allow_orders=True,
) as broker:
    price = broker.fetch_order_book(SYMBOL).bids[0].price
    try:
        order = broker.create_order(SYMBOL, "buy", QUANTITY, order_type="limit", price=price)
        print("접수", order.order_id)

        time.sleep(1)
        rows = [row for row in broker.fetch_open_orders(SYMBOL)
                if row.order_id == order.order_id]
        # 내 주문이 정확히 한 줄이고 내용도 맞을 때만, 한 번 취소합니다.
        if (len(rows) == 1 and rows[0].symbol == SYMBOL and rows[0].side == "buy"
                and rows[0].quantity in (None, QUANTITY) and rows[0].price in (None, price)
                and 1 <= rows[0].remaining <= QUANTITY):
            broker.cancel_order(order.order_id, SYMBOL, rows[0].remaining)
            print("취소 접수", rows[0].remaining, "주")
        elif rows:
            print("미체결 내용이 주문과 다릅니다. 증권사 화면에서 확인하세요.")

        time.sleep(1)
        fills = [fill for fill in broker.fetch_fills(SYMBOL)
                 if fill.order_id == order.order_id]
        for fill in fills:
            print("체결", fill.quantity, "주", fill.price)
        if not rows and not fills:
            print("미체결에도 체결에도 없습니다. 증권사 화면에서 확인하세요.")
    except kt.OrderOutcomeUnknown:
        print("접수됐을 수도 있습니다. 다시 보내지 말고 미체결과 체결을 확인하세요.")
    except kt.BrokerRejected as error:
        print("거절", error.reason, error.detail)
```

- **접수는 체결이 아닙니다.** 체결됐는지는 `fetch_fills`와 잔고로 확인하세요.
- **`OrderOutcomeUnknown`이 나오면 같은 주문을 다시 보내지 마세요.** 이미 접수됐을 수 있어
  두 번 주문될 수 있습니다. `fetch_open_orders`와 `fetch_fills`를 먼저 보세요.
  주문 도중 프로그램이 꺼졌을 때도 마찬가지입니다.
- KTradeLink는 주문을 자동으로 다시 보내지 않습니다.
- 시장가는 `order_type="market"`이고 `price`를 넣지 않습니다. 파는 주문은 `"sell"`입니다.
- 가격은 원 단위 정수입니다. 호가 단위가 맞는지는 검사하지 않으므로, 맞지 않으면 키움이 거절합니다.
- 정정은 `amend_order(주문번호, 종목, 수량, price=새가격)`입니다. 정정하면 **새 주문번호**가
  나오니 다음 정정이나 취소에는 새 번호를 쓰세요.
- 주문번호는 앞의 0까지 그대로 쓰는 일곱 자리 문자열입니다. 자릿수가 다르면 보내지 않고
  `invalid_order_id`를 냅니다.
- 같은 주문이 여러 줄로 오거나 내용이 다르면 예제처럼 취소하지 말고 직접 확인하세요.
- 장이 끝난 뒤에는 `broker_paper_market_closed`로 거절됩니다.
- `broker_paper_account_not_for_orders`(`RC5006`)는 **개인공매도 이수 전용 모의 계좌**라는 뜻입니다. 이런 계좌는
  시세와 잔고 조회는 되지만 일반 주문은 거절됩니다. 상시모의투자 → 주식/선물옵션에서 신청한 계좌를 쓰세요.
- `broker_paper_account_ended`(`RC4091`)는 모의투자 기간이 끝나 다시 신청해야 한다는 뜻입니다. 미국 모의투자용 계좌로
  국내 주문을 냈을 때도 이 오류가 나왔습니다.
- 체결 한 줄이 체결 한 번인지 주문 전체의 합계인지는 키움 문서에 없습니다. 더하기 전에
  직접 확인하세요.

## 15. 메리츠 실전 시세

메리츠는 [모의투자를 제공하지 않습니다](../brokers/meritz-reads-2026-12-22.md). 그래서 **실제 계좌의 키**로 실전 서버에 접속합니다.
KTradeLink가 메리츠에 보내는 것은 토큰 발급과 시세 요청, 그리고 직접 허용했을 때의 [잔고 조회](#16-메리츠-일봉과-실전-잔고)와 [주문](#메리츠-실전-주문)뿐입니다.
같은 키로 다른 프로그램도 실제 주문을 낼 수 있으니 특히 조심해서 보관하세요.

사용자 폴더에 `.ktradelink/meritz-live` 폴더를 만들고, [메리츠 Open API](https://openapi.imeritz.com/howto-use)에서
발급받은 키를 키움과 같은 이름으로 넣으세요. 계좌가 둘 이상이면 선언할 때 `account`에 끝자리를 넣습니다.
메신저나 채팅으로 보내지 말고 저장소 폴더에도 넣지 마세요.

- `<계좌번호>_appkey.txt`: App Key
- `<계좌번호>_secretkey.txt`: App Secret

메리츠는 모든 조회에 이 PC의 MAC 주소(랜카드 고유번호)를 요구합니다. 메리츠를 선언하면 KTradeLink가 찾아
넣으므로 따로 준비할 것은 없습니다. 이 값은 메리츠 서버로만 전송되고 화면에는 나오지 않습니다.

```python
import time

import ktradelink as kt

with kt.open_broker("meritz", "live") as broker:
    try:
        ticker = broker.fetch_ticker("005930")
        print("현재가", ticker.last, "시가", ticker.open, "고가", ticker.high, "저가", ticker.low)
        time.sleep(0.5)    # 바로 이어서 부르면 호출 간격 제한에 걸립니다.
        book = broker.fetch_order_book("005930")
        if book.asks and book.bids:
            print("매도", book.asks[0].price, "매수", book.bids[0].price)
        else:
            print("지금은 한쪽이나 양쪽 호가가 비어 있습니다.")
    except kt.KTradeLinkError as error:
        print("실패", error.stage, error.reason, error.detail)
```

- 메리츠에는 접속하는 프로그램의 이름도 전송됩니다. 정하지 않으면 `python-http-client/3`이라는 일반적인 이름을 씁니다.
  자기 프로그램 이름을 쓰려면 `kt.open_broker("meritz", "live", meritz_client_name="my-app/1.0")`처럼
  넣으세요. 영문자, 숫자, `.`, `_`, `-`로 64자까지 쓰고, 첫 글자는 영문자나 숫자여야 합니다. 뒤에 `/버전`을
  32자까지 붙일 수 있습니다. 이름이나 계좌번호 같은
  개인 정보는 넣지 마세요. 실제로 토큰 발급을 확인한 것은 기본 이름뿐입니다.
- 실패하면 `rsp_cd: IGW50024`처럼 메리츠 오류 코드가 함께 나옵니다. 메리츠 안내문은 출력하지 않습니다.
- `broker_answered_with_web_page`는 메리츠가 토큰 발급이나 조회 요청에 웹 페이지로 응답했다는 뜻입니다. 차단이나 점검 안내일 수 있으니
  반복해서 호출하지 말고 메리츠 공지를 확인하세요.
- 호가가 비어 있으면 `asks`나 `bids`가 빈 목록입니다. 2026년 12월 22일 밤에 ETF 두 종목이 그랬습니다.
  값을 쓰기 전에 예제처럼 먼저 확인하세요.
- 장이 끝난 뒤의 `last`와 `low`는 정규장 종가, 저가와 다를 수 있습니다. [5장](#5-현재가)을 보세요.
- [분봉과 체결 목록](#13-분봉과-종목-목록)도 읽을 수 있습니다. 한 번에 40개씩입니다.

## 16. 메리츠 일봉과 실전 잔고

**실제 계좌의 돈과 보유 종목**을 읽는 예제입니다. 2026년 12월 22일에 조회가 되는 것은 확인했지만,
금액을 증권사 화면과 비교하지는 않았습니다.
`allow_account=True`를 넣어야 잔고를 읽습니다. 일봉만 필요하면 빼세요.

```python
import time
from datetime import datetime, timedelta, timezone

import ktradelink as kt

KST = timezone(timedelta(hours=9))


def midnight(days_ago):
    today = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((today - timedelta(days=days_ago)).timestamp() * 1000)


with kt.open_broker("meritz", "live", allow_account=True) as broker:
    try:
        for bar in broker.fetch_ohlcv(
            "005930", "1d", since=midnight(7), until=midnight(0),
            adjustment="adjusted", session="extended",
        ):
            print(bar.session_date, bar.open, bar.high, bar.low, bar.close, bar.volume)

        time.sleep(0.5)
        cash = broker.fetch_balance()
        print("예수금", cash.deposit, "D+2", cash.deposit_d2)
        print("주문가능", cash.orderable_amount, "출금가능", cash.withdrawable_amount)

        time.sleep(0.5)
        for position in broker.fetch_positions():
            print(position.symbol, position.name, position.quantity, "주")
            print("  매입가", position.average_price, "평가손익", position.profit)
    except kt.KTradeLinkError as error:
        print("실패", error.stage, error.reason, error.detail)
```

**일봉**
- `session="extended"`를 꼭 넣어야 합니다. 가격과 거래량에 정규장이 끝난 뒤의 거래가 들어 있습니다.
- **키움에서 `session="extended"`로 받은 일봉과 거의 같습니다.** 2026년 12월 23일에 5개 종목을 비교했더니 분배금처럼 과거 가격을
  고치는 일이 있었던 것으로 보이는 종목은 그 이전의 수정주가가 달랐습니다. 수정하기 전 가격은 확인한 날에 모두 같았습니다.
  수정하는 방식은 증권사마다 다릅니다. [메리츠의 KRX 거래량이 적은 날](#7-일봉)도 있습니다.
- 정규장만의 값이 필요하면 [키움 일봉](#7-일봉)을 쓰세요. 메리츠는 정규장만의 거래량을 주지 않습니다.
- 한 번에 최대 1년까지입니다. 필요한 날짜가 빠졌으면 일부만 주지 않고 `IncompleteMarketData`를 냅니다.
- 메리츠는 일봉 응답에 종목코드를 넣지 않습니다. 그래서 다른 종목의 값인지 대조하지 못합니다.

**잔고와 보유 종목**
- 주문가능금액은 현금만으로 살 수 있는 금액입니다.
- 메리츠는 팔 수 있는 수량을 알려 주지 않습니다. `sellable_quantity`는 항상 `None`입니다.
- **해외 주식은 결과에 없습니다.** 가격이 원화가 아니라서 뺍니다. 해외 주식만 있으면 빈 목록이 나옵니다.
  미국 주식은 [아래처럼](#메리츠-미국-잔고) 따로 읽습니다.
- 나머지 규칙은 [키움 모의 잔고](#12-모의-계좌-잔고)와 같습니다.

### 메리츠 미국 잔고

위 예제의 두 조회에 `venue="US"`를 넣으면 달러와 미국 주식을 읽습니다. `broker.fetch_balance(venue="US")`와
`broker.fetch_positions(venue="US")`입니다. 2026년 12월 23일에 실전 서버에서
두 조회가 되는 것을 확인했고, 금액을 증권사 화면과 비교하지는 않았습니다.

- **금액은 모두 달러**이고 `currency`가 `"USD"`입니다. 다른 통화의 잔고와 주식은 결과에 없습니다.
- 주문가능금액은 통합증거금을 쓰지 않는 일반 기준입니다. 달러 출금가능금액을 알려 주는 메리츠 조회는 찾지 못해 `None`입니다.
- `data: NoDollarRow`는 메리츠가 달러 항목을 보내지 않았다는 뜻입니다. 0달러로 바꿔 돌려주지 않습니다.
- **소수점 주식**은 `quantity`가 `Decimal("0.5")`처럼 나옵니다. 1주 단위면 정수입니다.
- `symbol`은 `AAPL`이라 시세 조회에 그대로 쓸 수 있고, `broker_symbol`은 메리츠의 코드인 `AAPL.OQ`입니다.
- 보유 종목이 30건을 넘으면 `IncompleteAccountData`를 냅니다. 일부만 돌려주지 않습니다.

설계와 아직 모르는 점은 [ADR 0046](../decisions/0046-meritz-us-account-reads.md)에 있습니다.

### 메리츠 미체결과 체결

> 실제 응답으로는 [미국 미체결 두 건](../brokers/meritz-orders-2026-12-24.md)만 확인했습니다. 국내 조회와 체결된 주문은 아직
> 확인하지 않았으니, 결과를 증권사 화면과 비교해 보세요.

메리츠 앱이나 다른 곳에서 낸 **오늘 주문**을 조회합니다. 잔고처럼
`allow_account=True`가 필요합니다.

- 국내는 `broker.fetch_open_orders()`와 `broker.fetch_fills()`, 미국은 여기에 `venue="US"`를 넣습니다.
- 국내의 오늘은 한국 날짜입니다. 미국의 오늘이 언제 바뀌는지는 메리츠 문서에 없습니다.
- **체결은 주문마다 한 줄**이고, `quantity`는 그 주문에서 지금까지 체결된 수량입니다.
- 국내 체결에는 수수료와 세금이 없어 `None`입니다. 미국 체결에는 `commission`이 있습니다.
- 주문이 많아 여러 쪽으로 나뉘면 일부만 돌려주지 않고 `IncompleteAccountData`가 납니다.

설계와 아직 모르는 점은 [ADR 0047](../decisions/0047-meritz-order-lookups-and-us-minutes.md)에 있습니다.

### 메리츠 실전 주문

**메리츠에는 모의투자가 없어 모든 주문이 진짜 돈으로 나갑니다.** 실제 계좌에서는 2026년 12월 24일에
[미국 주식 1주 지정가 주문 두 건과 취소](../brokers/meritz-orders-2026-12-24.md)만 확인했습니다. **국내 주문, 정정, 실제 체결은 가짜 응답으로만
시험했습니다.** 같은 코드를 키움 모의투자에서 먼저 시험하세요.

```text
kt.open_broker("meritz", "live", allow_account=True, allow_orders=True, allow_live_orders=True)

broker.create_order("005930", "buy", 1, order_type="limit", price=50000)              # 국내
broker.create_order("KO", "buy", 1, order_type="limit", price=Decimal("50.25"), venue="US")  # 미국
broker.cancel_order(receipt.order_id, "005930")               # 남은 수량 전부 취소
broker.cancel_order(receipt.order_id, "KO", venue="US")
```

- **지정가만 됩니다.** 시장가, 예약, 신용 주문과 소수점 주식은 막혀 있습니다.
- **오류가 나면 대부분 `OrderOutcomeUnknown`입니다.** 메리츠는 거절도 장애도 똑같은 오류로 알려서, 접수되지 않았다고 확신할 수
  없습니다. 다시 보내지 말고 [미체결과 체결](#메리츠-미체결과-체결), 메리츠 앱을 먼저 확인하세요. `detail`에 메리츠의 오류 코드가 있습니다.
- `order_held_by_warning`은 메리츠가 경고를 띄우고 **접수하지 않았다**는 뜻입니다. KTradeLink는 경고에 대신 동의하지 않습니다.
- 정정하면 주문번호가 바뀝니다. 다음 정정이나 취소에는 새 번호를 쓰세요.
- 국내 주문을 정정하면 원래 종류와 상관없이 **새 가격의 지정가 주문**으로 요청합니다. 다른 앱에서 낸 시장가, 스톱 주문이나
  NXT, SOR 주문은 그 앱에서 정정하고 취소하세요.
- 미국 주문의 정정과 취소는 먼저 오늘의 미체결을 읽습니다. 정상적인 지정가 주문인지, 종목, 거래소, 수량이 맞는지
  확인되지 않으면 보내지 않고 `order_not_in_open_list`를 냅니다. 이때는 메리츠 앱에서 직접 취소하세요. 거래소가 헷갈리면
  `venue="US"`를 쓰세요.
- 시세와 동떨어진 가격도 체결될 수 있습니다. [주문 한도](#주문-한도)를 함께 정해 두세요.

시세와 먼 가격으로 낸 주문도 두 번 모두 거절되지 않았습니다. 설계와 아직 모르는 점은
[ADR 0048](../decisions/0048-meritz-limit-orders.md)에 있습니다.

## 17. 키움 실전 잔고와 주문

**실제 계좌이고, 주문하면 진짜 돈이 움직입니다.** 실전 서버에서 조회가 되는 것은 확인했지만 금액은
증권사 화면과 비교하지 않았고, 실전 주문은 한 번도 보내지 않았습니다.
모의투자에서 같은 코드를 충분히 시험한 뒤에 쓰세요.

**실전용** 키 두 개를 `.ktradelink/kiwoom-live` 폴더에 [3장](#3-키-준비)과 같은 이름으로 넣습니다.

```python
import time

import ktradelink as kt

with kt.open_broker("kiwoom", "live", account="1234", allow_account=True) as broker:
    cash = broker.fetch_balance()
    print("예수금", cash.deposit, "주문가능", cash.orderable_amount)

    time.sleep(0.5)
    for position in broker.fetch_positions():
        print(position.symbol, position.name, position.quantity, "주")
```

값을 읽는 규칙은 [모의 계좌 잔고](#12-모의-계좌-잔고)와 같습니다.

실전 주문은 선언에 `allow_live_orders=True`까지 넣어야 나갑니다. 주문하는 코드는 [모의 주문](#14-모의-주문)과 같습니다.

```text
kt.open_broker("kiwoom", "live", account="1234",
               allow_account=True, allow_orders=True, allow_live_orders=True)
```

- **모의 코드에서 `"paper"`를 `"live"`로 바꾸기만 하면 주문되지 않습니다.** `live_orders_not_acknowledged`를 내고 멈춥니다.
- `allow_live_orders=True`는 모의투자에 넣어도 오류입니다. 실전에서만, 필요할 때만 넣으세요.
- **주문 한 건의 금액과 수량은 [한도](#주문-한도)를 정해야만 막아 줍니다.** 주문 횟수와 손실은 내 코드에서 직접 제한하세요.
- 현금이 없어도 보유 주식을 파는 주문은 체결될 수 있습니다.
- `OrderOutcomeUnknown`이 나오면 다시 보내지 말고 미체결, 체결과 증권사 화면을 먼저 확인하세요.

### 주문 한도

숫자를 잘못 넣은 주문이 나가지 않도록 **주문 한 건의 한도**를 정할 수 있습니다. 모의투자와 실전에서 똑같이 동작합니다.
정하지 않으면 한도는 없습니다.

```text
kt.open_broker("kiwoom", "live", account="1234",
               allow_account=True, allow_orders=True, allow_live_orders=True,
               max_order_quantity=10,        # 한 번에 10주까지
               max_order_value=1_000_000,    # 국내 주문은 한 번에 100만 원까지
               max_order_value_usd=500)      # 미국 주문은 한 번에 500달러까지
```

한도를 넘으면 증권사에 보내지 않고 `InvalidParameter`를 냅니다. 새 주문과 정정에 적용하고, **취소는 막지 않습니다.**

| 오류 이름 | 뜻 |
| --- | --- |
| `order_quantity_above_limit` | 수량이 한도를 넘음 |
| `order_value_above_limit` | 가격 × 수량이 한도를 넘음 |
| `market_order_value_unknown` | 금액 한도를 정하면 시장가는 보내지 않음. 체결 가격을 미리 알 수 없기 때문 |
| `order_value_limit_missing_for_currency` | 원화 한도만 정하고 미국 주문을 내거나, 그 반대인 경우 |
| `order_limit_needs_share_count` | 키움 미국 주문의 정정. 남은 수량을 보내지 않는 주문이라 비교할 수 없음. 취소하고 새로 주문하세요 |

- **한 건씩만 봅니다.** 같은 주문을 열 번 보내면 열 번 다 나갑니다. 하루 합계와 손실은 내 코드에서 따로 제한하세요.
- 수수료와 세금은 계산에 넣지 않습니다.
- `BrokerEngine`에서는 `add_broker`에 같은 이름으로 넣습니다.

설계는 [ADR 0049](../decisions/0049-order-limits.md)에 있습니다.

## 18. 미국 주식 시세

미국 주식의 **현재가, 호가, 일봉**을 읽습니다. 키움과 메리츠는 실제 서버에서 확인했고,
[한국투자, LS, DB, 토스](#한국투자-ls-db-토스)는 **아직 확인하지 않았습니다.** 국내 주식과 다른 점은 `venue="US"`를 넣는 것입니다.
주문은 [키움 모의투자](#미국-모의-주문과-잔고)와 [메리츠 실전](#메리츠-실전-주문)에서, 잔고는 키움 모의투자와 [메리츠](#메리츠-미국-잔고)에서 됩니다. [분봉과 체결](#미국-분봉)은
키움과 메리츠에서 되고, 종목 목록은 아직 없습니다.

```python
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import ktradelink as kt

TODAY = datetime.now(ZoneInfo("America/New_York")).replace(hour=0, minute=0, second=0, microsecond=0)


def midnight(days_ago):
    return int((TODAY - timedelta(days=days_ago)).timestamp() * 1000)


with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    ticker = broker.fetch_ticker("NVDA", venue="US")
    print(ticker.last, ticker.currency)          # 달러(USD)

    time.sleep(1.3)
    book = broker.fetch_order_book("NVDA", venue="US", limit=5)
    if book.asks and book.bids:
        print(book.asks[0].price, book.bids[0].price)

    candles = broker.fetch_ohlcv(
        "NVDA", "1d", since=midnight(14), until=midnight(0), venue="US",
        adjustment="adjusted", session="extended",
    )
    for candle in candles:
        print(candle.session_date, candle.close, candle.volume)
```

메리츠는 `kt.open_broker("meritz", "live")`로 바꾸면 **나머지 코드는 그대로** 됩니다.

`venue="US"`는 증권사마다 다른 점을 맞춰 줍니다. 종목 코드는 아래 표의 첫 칸처럼 넣으세요.

| 넣는 코드 | 예 | 키움이 쓰는 값 | 메리츠가 쓰는 값 |
|---|---|---|---|
| 일반 종목 | `SPY` | `SPY`, `"NYSE"` | `SPY`, `"AMEX"` |
| 클래스 주식은 점 | `BRK.B` | `BRKb`, `"NYSE"` | `BRK.B`, `"NYSE"` |
| 우선주와 일부 상장 채권은 줄표 | `ALL-B` | `ALL_pb`, `"NYSE"` | `ALL-B`, `"NYSE"` |

- **처음 한 번은 더 걸립니다.** 종목마다 거래소를 먼저 물어봅니다. 키움은 1~2번, 메리츠는 1~3번 더 조회하고,
  찾은 거래소는 연결해 둔 동안 24시간 기억합니다. 키움은 조회 간격 때문에 처음에 1~3초쯤 걸립니다.
- **결과의 `venue`:** 그 증권사가 말한 거래소입니다. SPY처럼 증권사마다 다를 수 있습니다.
- **없는 종목:** `InvalidSymbol`(`us_symbol_not_found`)이 납니다. 최근에 상장되었거나 코드가 바뀐 종목은 한 증권사에만
  있을 수 있습니다. 반대로 상장폐지된 종목이 키움 목록에 남아 있기도 합니다.
- **없는 종류:** 뉴욕거래소의 워런트와 신주인수권은 두 증권사의 종목 목록에 없었습니다.
- **거래소를 직접 정할 때:** `venue="NASDAQ"`, `"NYSE"`, `"AMEX"`를 넣으면 추가 조회 없이 바로 보냅니다. 이때는
  표의 증권사별 코드와 거래소를 그대로 넣어야 합니다. 틀리면 키움은 `BrokerRejected`, 메리츠는
  `ResponseSchemaError`이고 메리츠 일봉은 `IncompleteMarketData`입니다.
- **통화:** 가격은 달러이고 원화로 바꾸지 않습니다. `currency`가 `"USD"`인지로 구분할 수 있습니다.
- **조회 간격:** 현재가와 호가를 합쳐 1.2초에 한 번, 일봉은 따로 1.2초에 한 번입니다. 모의 서버가 이보다
  빠른 조회를 거절했습니다. 이 간격은 키움에만 해당합니다.
- **개장 전:** 키움은 시가, 고가, 저가가 `None`이고, 메리츠는 정규장 전 값으로 보이는 가격을 줍니다. 현재가와 거래량에는 정규장 전 거래가 들어 있습니다.
- **일봉 날짜:** 뉴욕 날짜입니다. `midnight`처럼 뉴욕 시간 자정으로 기간을 정하세요. 서머타임은 자동으로 맞춰집니다.
- **일봉 기간:** 키움은 한 번에 약 100일(5개월)까지입니다. 메리츠는 800일도 한 번에 조회됐습니다. 더 길어서 나눠 오면 `IncompleteMarketData`가 나오니 기간을 나눠
  조회하세요.
- **빠진 날:** 국내 일봉과 달리 빠진 날짜를 찾아내지 못합니다. 미국 휴장일 자료가 없기 때문입니다.
- **오늘 봉:** 아직 끝나지 않은 봉이니 과거와 비교하는 계산에서는 빼세요. 개장 전에는 두 증권사의 값이 다르고,
  키움은 시가, 고가, 저가가 모두 전일 종가로 나옵니다. 개장 3분 뒤에는 이 세 값이 두 증권사에서 같았습니다.
- **지난 봉:** 엔비디아 41일과 코카콜라 84일은 두 증권사의 가격과 거래량이 모두 같았습니다.

확인한 범위는 [키움 기록](../brokers/kiwoom-us-reads-2026-12-22.md)과 [메리츠 기록](../brokers/meritz-us-reads-2026-12-22.md)에 있습니다.

### 미국 분봉

키움과 메리츠에서 됩니다. `broker.fetch_minute_ohlcv("NVDA", 5, venue="US")`처럼 넣으면 5분봉이 오래된 것부터 옵니다.

- 간격은 [국내 분봉](#13-분봉과-종목-목록)과 같습니다. 한 번에 **키움은 100개(확인했을 때), 메리츠는 40개까지** 옵니다.
- `until_date`는 키움에서만 되고, **뉴욕 날짜** 기준입니다.
- 키움의 60분봉은 매시 30분에 시작합니다. 메리츠의 60분봉은 정각에 시작하므로 서로 비교할 수 없습니다.
- **한국 낮 시간의 봉도 섞입니다.** 2026년 12월 23일 낮 12시 18분에 조회했을 때 `KO`의 마지막 1분봉은 낮 12시 2분 것이었습니다.
  정규장 봉만 쓰려면 `timestamp`로 고르세요. 거래소 표시만으로는 구분되지 않습니다.
- `timestamp`는 키움 분봉처럼 봉이 **시작한 시각**입니다. 메리츠는 끝나는 시각을 보내므로 KTradeLink가 맞춰 줍니다.
- **마지막 봉은 아직 끝나지 않았을 수 있습니다.** 계산에 쓰기 전에 빼는 것이 안전합니다.
- 정규장 전후의 봉도 들어 있고, 중간에 빠진 봉이 있을 수 있습니다.
- 메리츠가 수정주가인지 밝히지 않아 `adjustment`는 `"unspecified"`입니다. 키움은 수정주가를 요청하므로 `"adjusted"`입니다.

**체결 목록**은 `broker.fetch_trades("NVDA", venue="US")`처럼 읽고, 두 증권사에서 같은 코드로 됩니다. **틱봉**은
`broker.fetch_tick_ohlcv("NVDA", 10, venue="US")`이고 키움만 됩니다. 규칙은 [국내](#13-분봉과-종목-목록)와 같습니다.
`time`은 뉴욕 시간입니다. 키움은 미국 체결의 시각을 **분 단위로만** 보내서 초가 항상 `00`입니다. 메리츠는 수량이 0인 체결도 보냅니다.

**두 증권사의 미국 분봉은 거래량이 많이 다를 수 있습니다.** 2026년 12월 23일 한국 낮에 비교했을 때, 같은 시각의 봉인데 메리츠의 거래량이
키움보다 훨씬 적은 경우가 많았습니다. 집계하는 체결이 서로 다른 것으로 보입니다. 미국 장이 열린 직후에도 `NVDA`의 1분봉은 40개 중
1개만 거래량이 같았고, `KO`와 `BRK.B`는 26개와 31개가 같았습니다. 실시간 체결의 수도 `NVDA`에서는 메리츠가 훨씬 적었습니다.

### 미국 모의 주문과 잔고

> 2026년 12월 23일에 [모의 서버에서](../brokers/kiwoom-us-reads-2026-12-22.md#orders) 한 종목 1주로 매수, 정정, 취소, 매도와
> 조회를 확인했습니다. 일부만 체결되는 경우와 거절되는 경우는 아직 확인하지 않았습니다. 키움 **모의투자에서만** 되고, 실전 계좌로는 보내지 않습니다.

**미국 모의투자는 국내와 따로 신청합니다.** 키움 홈페이지의 모의투자 > 상시모의투자 > 해외주식 > 참가신청입니다. 계좌번호가
새로 생기므로, 그 계좌의 키를 따로 받아 [키 폴더](#3-키-준비)에 넣고 `account`에 새 계좌의 끝자리를 적으세요.

[국내 모의 주문](#14-모의-주문)과 같은 방법에 `venue="US"`를 넣습니다. 먼저 14장의 주의점을 읽어 주세요.
아래 예제는 달러를 확인하고, 가장 높은 매수 호가보다 5% 낮은 가격에 1주를 주문한 뒤, 남아 있으면 취소합니다.

```python
import time
from decimal import Decimal

import ktradelink as kt

SYMBOL = "NVDA"

with kt.open_broker(
    "kiwoom", "paper", account="1234", allow_account=True, allow_orders=True,
) as broker:
    cash = broker.fetch_balance(venue="US")
    print("주문가능", cash.orderable_amount, cash.currency)

    bids = broker.fetch_order_book(SYMBOL, venue="US").bids
    price = (bids[0].price * Decimal("0.95")).quantize(Decimal("0.01"))
    try:
        order = broker.create_order(
            SYMBOL, "buy", 1, order_type="limit", price=price, venue="US",
        )
        print("접수", order.order_id)

        time.sleep(1.3)
        rows = [row for row in broker.fetch_open_orders(venue="US")
                if row.order_id == order.order_id]
        # 내 주문이 정확히 한 줄이고 내용도 맞을 때만, 한 번 취소합니다.
        if (len(rows) == 1 and rows[0].symbol == SYMBOL and rows[0].side == "buy"
                and rows[0].quantity in (None, 1) and rows[0].price in (None, price)
                and rows[0].remaining == 1):
            broker.cancel_order(order.order_id, SYMBOL, venue="US")
            print("취소 접수")
        else:
            print("미체결 내용을 증권사 화면에서 확인하세요.")
    except kt.OrderOutcomeUnknown:
        print("접수됐을 수도 있습니다. 다시 보내지 말고 미체결과 체결을 확인하세요.")
    except kt.BrokerRejected as error:
        print("거절", error.reason, error.detail)
```

국내 주문과 다른 점입니다.

- **지정가만 됩니다.** 가격은 달러이고 소수점 넷째 자리까지 넣을 수 있습니다. `213.04` 같은 실수(float) 대신
  `Decimal("213.04")`로 넣으세요.
- **정정과 취소에는 수량을 넣지 않습니다.** 키움에 수량을 보내는 칸이 없어서, 남은 수량 전부가 바뀌거나 취소됩니다.
  정정은 `amend_order(주문번호, 종목, price=새가격, venue="US")`입니다.
- **주문번호는 아홉 자리**입니다. 받은 그대로 쓰세요.
- **주문 간격은 1.2초**입니다. 더 빠르면 보내지 않고 `local_rate_limit`를 냅니다. 잔고, 미체결 같은 계좌 조회끼리도 같습니다.
- **응답이 없을 때가 있습니다.** 시험 중 취소 한 번이 5초 안에 답을 받지 못해 `OrderOutcomeUnknown`이 났고, 실제로는
  취소되지 않은 상태였습니다. 이때는 미체결부터 조회하세요. `open_broker`에 `timeout_ms=20_000, deadline_ms=40_000`을 넣으면
  더 오래 기다립니다.
- **잔고, 보유 종목, 미체결, 체결**은 `fetch_balance`, `fetch_positions`, `fetch_open_orders`, `fetch_fills`에
  `venue="US"`를 넣습니다. 종목을 골라 조회할 수는 없습니다.
- **조회 결과의 종목 코드는 키움 표기**입니다. `BRK.B`로 주문해도 미체결에는 `BRKb`로 나옵니다.
- **정정과 취소에도 `venue="US"`를 넣으세요.** 그러면 `BRK.B`와 `BRKb`를 둘 다 쓸 수 있습니다. `venue="NYSE"`처럼 거래소를
  직접 넣으면 종목 코드를 바꾸지 않고 보내므로, 이때는 미체결에 나온 `BRKb`를 써야 합니다.
- **처음 주문하는 종목은 거래소를 먼저 물어봅니다.** 이 조회가 실패하면 주문은 나가지 않은 것입니다.
- **달러가 없으면** 주문이 거절될 수 있습니다. 원화 예수금과는 따로 보세요. `fetch_balance(venue="US")`의 `error.detail`이
  `result_list: NoDollarRow`이면 키움이 그 계좌의 달러 항목을 보내지 않은 것입니다. 국내 모의투자용 계좌로 연결했을 때
  이렇게 나왔습니다.

설계와 아직 모르는 점은 [ADR 0045](../decisions/0045-kiwoom-us-paper-orders.md)에 있습니다.

### 한국투자, LS, DB, 토스

> **실제 서버 미확인입니다.** 공식 문서를 보고 만들어 가짜 응답으로만 시험했습니다. 실제 응답이 문서와 다르면
> 오류가 날 수 있습니다. 처음에는 증권사 앱의 값과 비교해 보세요.

쓰는 방법은 위 예제와 같습니다. `open_broker`에 넣는 증권사 이름만 `"kis"`, `"ls"`, `"db"`, `"toss"`로 바꾸면 됩니다.
두 곳은 옵션이 더 필요하고, 뜻은 [연결 설명](public-fetch-ticker.md)에 있습니다.

- 한국투자: `kis_expiry_timezone=timezone(timedelta(hours=9))`
- DB: `db_production_key_acknowledged=True, db_no_prior_token_acknowledged=True`

| 증권사 | 현재가 | 호가 | 일봉 | `BRK.B` 같은 코드 |
|---|---|---|---|---|
| 한국투자 실전 | 전부 | 최대 10호가 (문서로 확인되는 것은 1호가) | 됨 | `BRK.B` 됨, `ALL-B`는 안 됨 |
| 한국투자 모의 | 시가, 고가, 저가 없음 | 안 됨 | 됨 | 위와 같음 |
| LS | 전일 종가 없음 | 10호가 | 한 번에 최대 500일 | 안 됨 |
| DB | 전일 종가 없음 | 5호가 | 됨 | 안 됨 |
| 토스 | 현재가만 | 증권사가 주는 만큼 | 한 번에 최대 200일 | 안 됨 |

- **없는 값**은 `None`입니다.
- **안 되는 코드**는 보내기 전에 `InvalidSymbol`(`us_symbol_spelling_unverified`)로 멈춥니다. 증권사의 표기를
  확인하지 못했고, 추측해서 보내면 다른 종목이 나올 수 있기 때문입니다.
- **결과의 `venue`가 `"US"`일 때:** 증권사가 거래소를 구분해 주지 않은 종목입니다. LS는 뉴욕거래소와 아멕스를 한
  코드로 씁니다.
- **일봉의 `IncompleteMarketData`:** 받은 자료가 요청한 첫날까지 닿는지 확인되지 않았다는 뜻입니다. 기간을 줄이세요.
  최근 상장한 종목은 `since`를 상장일보다 뒤로 정해야 합니다.

- **처음 연결할 때:** 키움과 메리츠의 첫 연결에서 겪은 문제를 이 네 곳에도 미리 대비했지만, 실제 서버에서
  확인한 것은 아닙니다. 실패하면 `error.reason`과 `error.detail`을 먼저 보세요.

| `error.reason` | 확인할 것 |
|---|---|
| `broker_answered_with_web_page` | 차단이나 점검 안내일 수 있습니다. 반복 호출하지 말고 증권사 공지를 보세요. |
| `broker_credentials_rejected` | 키를 바꿔 넣었거나 폐기한 키인지 보세요. |
| `broker_ip_mismatch` | 접속하는 컴퓨터의 IP를 증권사에 등록했는지 보세요. 토스는 토스증권 WTS의 설정 > Open API에서 등록합니다. |
| `broker_permission_denied` | 그 기능을 쓸 권한을 신청했는지 증권사에 확인하세요. |
| `broker_rate_limit_exceeded` | 호출 간격을 늘리세요. |

근거와 문서에 없는 점은 [네 증권사 기록](../brokers/us-quotes-four-brokers-2026-12-22.md)에 있습니다.

## 19. 실시간 체결과 호가

체결되거나 호가가 바뀔 때마다 증권사가 보내 주는 값을 받습니다. **키움(모의, 실전)과 메리츠**에서 국내와 미국 주식이 됩니다.

```python
import ktradelink as kt
from ktradelink.models import StreamBook, StreamGap, StreamTrade

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    with broker.stream(["005930", "000660"]) as stream:
        for _ in range(20):
            event = stream.read(timeout=10)
            if event is None:
                print("10초 동안 새 소식 없음")
            elif isinstance(event, StreamTrade):
                print("체결", event.symbol, event.time, event.price, event.volume)
            elif isinstance(event, StreamBook) and event.bids and event.asks:
                print("호가", event.symbol, event.bids[0].price, event.asks[0].price)
            elif isinstance(event, StreamGap):
                print("빠진 구간", event.reason, event.dropped)
```

`"1234"`는 키움 모의 계좌번호 끝 네 자리입니다. 계속 받으려면 `for event in stream:`으로 쓰고, `Ctrl+C`로 멈춥니다.

- **골라 받기:** `channels=("trades",)`는 체결만, `channels=("order_book",)`는 호가만 받습니다. 도중에 종목을 바꿀 수는
  없습니다. 멈추고 새로 여세요.
- **미국 주식:** `broker.stream(["NVDA", "BRK.B"], venue="US")`처럼 씁니다. 국내와 미국은 한 번에 섞을 수 없습니다.
- **비동기:** `async with await engine.stream("kiwoom", ["005930"]) as stream:` 안에서 `async for event in stream:`을 씁니다.

### NXT와 통합 실시간

국내 주식은 `venue`로 시장을 고릅니다. 넣지 않으면 KRX입니다.

```python
import ktradelink as kt

with kt.open_broker("kiwoom", "paper", account="1234") as broker:
    with broker.stream(["005930"], channels=("trades",), venue="BROKER_COMPOSITE") as stream:
        for _ in range(20):
            event = stream.read(timeout=10)
            if isinstance(event, kt.models.StreamTrade):
                print(event.executed_on, event.time, event.price, event.volume)
```

| | KRX | NXT (`"NXT"`) | 통합 (`"BROKER_COMPOSITE"`) |
|---|---|---|---|
| 키움 | 체결, 호가 | 체결, 호가 | 체결, 호가 |
| 메리츠 | 체결, 호가 | **체결만** | **체결만** |

- **메리츠는 NXT와 통합의 실시간 호가를 제공하지 않습니다.** 공식 문서에 없고, 있을 만한 이름으로 요청해도 [서버가 거절했습니다](../brokers/market-hours-2026-12-24.md#search-for-a-real-time-book-of-nxt-at-meritz).
  메리츠에서는 `channels=("trades",)`를 꼭 넣으세요. 넣지 않으면 `stream_channel_not_enabled` 오류가 납니다. KRX 호가로 대신하지 않습니다.
- 메리츠에서 NXT나 통합 호가가 필요하면 `fetch_order_book(종목, venue="NXT")`를, 통합은 `venue="BROKER_COMPOSITE"`를 1~2초마다 조회하세요. 그 사이의 변화는 놓칠 수 있습니다.
- 체결의 `executed_on`은 체결된 시장입니다. 통합에서 증권사가 알려 주지 않으면 `None`입니다.
- NXT에서 거래되지 않는 종목은 처음 현재가를 확인할 때 오류가 나고 연결하지 않습니다. 여러 종목 중 하나만 그래도 전체가 연결되지 않으니,
  `fetch_ticker(종목, venue="NXT")`로 먼저 확인하세요. 메리츠는 그날 거래가 없는 종목도 연결되고 조용할 수 있습니다.
- **세 시장 모두 장중에 실제 서버에서 확인했습니다.** 같은 시간에 받은 체결 수는 두 증권사가 서로 달랐고, 이유는 모릅니다. 비교 기록은 [여기](../brokers/market-hours-2026-12-24.md)에 있습니다.

### 연결 수를 먼저 확인하세요

| | 키움 | 메리츠 |
|---|---|---|
| 동시 연결 | **계좌당 1개** (국내, 미국 합쳐서) | 2개 |
| 한 연결에서 받는 종목 | 종목 수 × 채널 수가 100까지 (KTradeLink가 정한 값) | 아래 자리 수로 20까지 |

키움은 같은 계좌로 하나 더 연결하면 **먼저 있던 연결이 끊깁니다.** 다른 프로그램이 연결해도 마찬가지입니다. 이때는
`stream_closed_by_broker` 오류로 끝나고 다시 연결하지 않습니다. 서로 계속 밀어낼 수 있기 때문입니다.

메리츠에서 국내 종목은 체결과 호가가 한 자리씩입니다. 미국 종목은 체결이 세 자리(주간거래, 정규장, 장 마감 후), 호가가 한 자리입니다.
그래서 둘 다 받으면 국내는 10종목, 미국은 5종목까지입니다.

### 값을 읽을 때 알아둘 점

- **끊기면 `StreamGap`이 나옵니다.** 2초, 4초, 8초 뒤에 최대 세 번 다시 연결합니다. 그사이의 체결은 채우지 않습니다. 증권사가
  거절한 경우에는 다시 연결하지 않고 오류로 끝납니다.
- **프로그램이 느리면 오래된 것부터 버립니다.** 10,000개까지 기다리고, 넘치면 `StreamGap`의 `dropped`가 버린 개수를 알려 줍니다.
- **조용한 것과 멈춘 것은 구분하기 어렵습니다.** `stream.last_received_at`이 마지막으로 시세를 받은 시각입니다. 거래가 잦은 종목이
  오래 조용하면 닫고 새로 여는 것이 안전합니다.
- **`timestamp`는 증권사가 날짜를 보낼 때만 있습니다.** 국내는 두 증권사 모두 시각(`time`)만 보내서 `None`입니다. 키움 미국 호가도
  그렇습니다. 이 컴퓨터가 받은 시각은 `received_at`에 있습니다.
- **키움 미국 체결의 시각은 분까지만** 있어서 초가 항상 `00`입니다.
- **`side`(매수, 매도)는 두 증권사의 국내 체결에 있습니다.** `"buy"`는 매수, `"sell"`은 매도입니다. 미국 체결에서는 `None`입니다.
- **메리츠의 `side`는 문서가 아니라 실제 값을 따릅니다.** 메리츠 문서는 `"1"`이 매수, `"2"`가 매도라고 하지만,
  [장중의 같은 체결 858건을 키움과 비교](../brokers/market-hours-2026-12-24.md#side-of-a-meritz-trade)했더니 855건이 반대였습니다. 그래서 `"1"`을 매도, `"2"`를 매수로 표시합니다.
  메리츠가 나중에 값을 문서에 맞게 바꾸면 이 표시가 반대가 됩니다. 받은 코드는 `side_code`에 그대로 있습니다.
- **키움 미국 체결의 `side_code`** 는 거래량에 붙은 `+`나 `-`입니다. 키움 문서에 그 뜻이 없어 `side`는 채우지 않습니다.
- **정규장 뒤에도 옵니다.** 시간외 거래도 체결로 나오고, 구분하는 표시는 없습니다. 예상 체결가는 거래가 아니라서 빼고
  `stream.ignored`에 개수만 셉니다.
- **미국 호가의 `delayed`:** 메리츠가 지연 시세라고 표시했는지입니다. 키움은 이런 표시가 없어 `None`입니다.

처음 열 때 종목마다 현재가를 한 번씩 조회합니다. 메리츠는 없는 종목을 구독해도 성공이라고 답하기 때문입니다. 키움은 요청 제한 때문에
종목마다 1.2초씩 걸립니다. 20종목이면 24초쯤입니다.

| `error.reason` | 뜻과 할 일 |
|---|---|
| `stream_closed_by_broker` | 키움 연결을 다른 프로그램이 가져갔을 수 있습니다. 하나만 켜 두세요. |
| `stream_session_limit` | 메리츠 연결이 이미 두 개입니다. |
| `stream_channel_not_enabled` | 그 시장에는 없는 채널입니다. 메리츠의 NXT와 통합은 `channels=("trades",)`만 됩니다. |
| `stream_already_open` | 이 연결에서 열 수 있는 실시간 시세를 이미 열었습니다. 먼저 닫으세요. |
| `too_many_stream_subscriptions` | 종목이나 채널을 줄이세요. |
| `stream_refused_by_broker` | 증권사가 연결이나 구독을 거절했습니다. `error.detail`의 코드를 보세요. |
| `stream_sign_in_refused` | 토큰이나 권한이 거절됐습니다. 새로 연결해도 같으면 키와 신청 상태를 확인하세요. |
| `http_rate_limited` | 요청이 너무 잦습니다. 잠시 쉬었다가 여세요. |
| `stream_reconnect_failed` | 세 번 다시 연결했지만 안 됐습니다. 인터넷과 증권사 공지를 보세요. |
| `stream_message_invalid` | 읽을 수 없는 메시지가 와서 멈췄습니다. `error.detail`과 함께 알려 주세요. |

## 더 보기

- [여러 증권사를 함께 쓰기](broker-engine.ko.md)
- [비동기 조회](async-engine.ko.md)
- [키 없이 연습하는 시뮬레이터](simulator.md)
- [모의투자 신청과 첫 조회](paper-smoke.md)
- [모든 문서 목록](README.md)
