# KTradeLink 사용 가이드

내 Python 코드에서 KTradeLink로 시세를 읽고 모의 주문을 내는 방법을 처음부터 순서대로 설명합니다.
15장을 뺀 예제는 모두 **키움증권 모의투자** 기준입니다.

- [1. 지금 할 수 있는 것](#1-지금-할-수-있는-것)
- [2. 설치](#2-설치)
- [3. 키 준비](#3-키-준비)
- [4. 연결 코드 만들기](#4-연결-코드-만들기)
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

## 1. 지금 할 수 있는 것

아직 개발 초기 단계(pre-alpha)입니다. 시세 조회와 키움 모의 계좌의
[잔고 조회](#12-모의-계좌-잔고), [주문](#14-모의-주문)이 됩니다. 실전 계좌는
[메리츠 잔고](#16-메리츠-일봉과-실전-잔고)만 읽을 수 있습니다. 실전 주문과 실시간 시세 연결은 없습니다.

| 증권사 | 모의투자 | 실전 |
| --- | --- | --- |
| 키움 `kiwoom` | 현재가, 호가, 일봉, 분봉, 종목 목록, 잔고, 주문 | 현재가, 호가, 일봉, 분봉, 종목 목록 |
| 한국투자 `kis` | 현재가, 호가 | 현재가, 호가 |
| LS `ls` | 없음 | 현재가 |
| DB `db` | 없음 | 현재가, 호가 |
| 토스 `toss` | 없음 | 현재가, 통합 호가, 종목 목록 |
| 메리츠 `meritz` | 없음 | 현재가, 호가, 일봉(정규장 뒤 거래 포함), 잔고 |

표는 코드가 구현된 범위입니다. 실제 서버에서 확인한 것은
[키움 모의투자 조회 일부](../brokers/kiwoom-paper-reads-2026-12-22.md)와
[메리츠 조회 일부](../brokers/meritz-reads-2026-12-22.md#wider-live-quotes)뿐입니다.
나머지는 공식 자료와 가짜 응답으로만 검사했습니다.

## 2. 설치

Python 3.11 이상, [rustup](https://rustup.rs/), C 빌드 도구가 필요합니다.
저장소 폴더에서 실행하세요.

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

연결이 되는지 먼저 한 번만 확인하려면 점검 도구를 쓰세요. 확인 문구와
계좌번호 끝자리를 묻는 것은 이 도구뿐입니다. 직접 만든 코드에서는 묻지 않습니다.

```powershell
python tools/paper_smoke.py --broker kiwoom --send-paper --show-price --key-dir "$HOME\.ktradelink\kiwoom-paper"
```

## 4. 연결 코드 만들기

아래 내용을 `common.py`로 저장하세요. 뒤의 예제는 모두 이 파일을 불러옵니다.

```python
import os
import re
import stat
import uuid
from pathlib import Path

import ktradelink as kt
from ktradelink.engine import BrokerEngine

FOLDER = Path.home() / ".ktradelink" / "kiwoom-paper"
MERITZ_FOLDER = Path.home() / ".ktradelink" / "meritz-live"    # 15장에서 씁니다.
KEY_FILE = re.compile(r"([0-9][0-9-]*)_(appkey|secretkey)\.txt", re.IGNORECASE)


def _is_plain(info):
    """링크가 아닌 일반 파일인지 확인합니다. 링크는 다른 계좌의 키일 수 있습니다."""
    link = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_ino != 0 and not link)


def _read_files(app_path, secret_path):
    """두 파일을 모두 확인한 뒤에 읽습니다. 그사이 파일이 바뀌었으면 멈춥니다."""
    checked = [app_path.lstat(), secret_path.lstat()]
    if not all(_is_plain(info) for info in checked):
        return None
    with app_path.open("rb") as app, secret_path.open("rb") as secret:
        for before, file in zip(checked, (app, secret), strict=True):
            opened = os.fstat(file.fileno())
            if not _is_plain(opened) or not os.path.samestat(before, opened):
                return None
        keys = [file.read().decode("utf-8-sig").strip() for file in (app, secret)]
    return keys if all(re.fullmatch(r"[!-~]{1,4096}", key) for key in keys) else None


def read_keys(folder, ending=""):
    """끝자리가 맞는 계좌가 정확히 하나이고 파일 한 쌍이 온전할 때만 읽습니다."""
    accounts = {}
    try:
        for path in folder.iterdir():
            if match := KEY_FILE.fullmatch(path.name):
                accounts.setdefault(match[1], []).append((match[2].lower(), path))
        found = [files for account, files in accounts.items()
                 if account.replace("-", "").endswith(ending)]
        if len(found) != 1 or sorted(kind for kind, _ in found[0]) != ["appkey", "secretkey"]:
            return None
        return _read_files(*(path for _, path in sorted(found[0])))    # appkey, secretkey 순서
    except (OSError, ValueError):
        return None    # 오류 원문에는 계좌번호가 든 경로가 있어 출력하지 않습니다.


def load_credentials(ending):
    """계좌번호 끝자리로 키를 고릅니다. 조금이라도 애매하면 멈춥니다."""
    keys = read_keys(FOLDER, ending) if re.fullmatch(r"[0-9]+", ending) else None
    if keys is None:
        raise SystemExit("키 파일을 확인하세요. 아무것도 보내지 않았습니다.")
    return kt.Credentials(*keys)


def open_kiwoom(ending, allow_account=False, allow_orders=False):
    credentials = load_credentials(ending)
    engine = BrokerEngine(environment="paper")
    engine.add_broker(
        "kiwoom", credentials=credentials,
        allow_network=True,        # 실제 통신을 허용합니다. 기본값은 차단입니다.
        accept_unverified=True,    # 아직 검증 중인 기능임을 알고 씁니다.
        allow_account=allow_account,  # 잔고 조회를 허용합니다. 기본값은 차단입니다.
        allow_orders=allow_orders,    # 모의 주문을 허용합니다. 기본값은 차단입니다.
    )
    return engine


def this_pc():
    """이 PC의 MAC 주소입니다. 찾지 못하면 uuid가 임의의 값을 만들므로 쓰지 않습니다."""
    node = uuid.getnode()
    return None if node >> 40 & 1 else f"{node:012X}"


def open_meritz(allow_account=False):
    """메리츠는 모의투자가 없어 실제 계좌의 키로 실전 서버에 접속합니다. 15장을 먼저 읽으세요."""
    mac = this_pc()
    if mac is None:
        raise SystemExit("이 PC의 MAC 주소를 찾지 못했습니다. 아무것도 보내지 않았습니다.")
    keys = read_keys(MERITZ_FOLDER)    # 계좌가 정확히 하나일 때만 읽습니다.
    if keys is None:
        raise SystemExit("키 파일을 확인하세요. 아무것도 보내지 않았습니다.")
    engine = BrokerEngine(environment="live")
    engine.add_broker(
        "meritz", credentials=kt.Credentials(*keys, meritz_mac_address=mac),
        allow_network=True, accept_unverified=True, allow_account=allow_account,
    )
    return engine
```

`키 파일을 확인하세요`가 나오면 다음을 확인하세요.

- 끝자리에 맞는 계좌가 폴더에 하나뿐인지. 둘 이상이면 숫자를 더 길게 넣습니다.
- 그 계좌의 `_appkey.txt`와 `_secretkey.txt`가 하나씩 있고 비어 있지 않은지.
- 바로 가기나 링크가 아니라 직접 옮겨 넣은 파일인지.

- 토큰은 첫 조회 때 자동으로 발급받고 유효한 동안 다시 씁니다. 조회할 때마다
  `open_kiwoom`을 부르지 말고 **한 번 열어서 계속** 쓰세요.
- `with`를 벗어나면 연결이 닫히고 메모리의 키와 토큰 참조를 버립니다.
- 환경은 `paper`와 `live` 중 하나를 직접 정합니다. 모의투자가 안 된다고
  실전 서버로 넘어가지 않습니다.

## 5. 현재가

`"1234"` 자리에 본인 모의 계좌번호의 끝 4자리를 넣으세요.

```python
from common import open_kiwoom

with open_kiwoom("1234") as engine:
    ticker = engine.fetch_ticker("kiwoom", "005930")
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

from common import open_kiwoom

with open_kiwoom("1234") as engine:
    for symbol in ("005930", "000660", "069500"):
        ticker = engine.fetch_ticker("kiwoom", symbol)
        print(symbol, ticker.last)
        time.sleep(0.5)
```

## 6. 호가

```python
from common import open_kiwoom

with open_kiwoom("1234") as engine:
    book = engine.fetch_order_book("kiwoom", "005930")
    if book.asks and book.bids:
        print("가장 싼 매도", book.asks[0].price, book.asks[0].quantity)
        print("가장 비싼 매수", book.bids[0].price, book.bids[0].quantity)
```

`asks`(매도)는 싼 순서, `bids`(매수)는 비싼 순서이고 각각 최대 10단계입니다.
상한가나 하한가처럼 한쪽 호가가 없으면 빈 목록일 수 있으니 예제처럼 먼저 확인하세요.

## 7. 일봉

기간은 한국 시간 자정을 밀리초로 바꿔서 넣습니다. `since`는 포함하고
`until`은 포함하지 않습니다. 정규장 일봉은 키움만 됩니다. 메리츠 일봉은
[정규장 뒤 거래가 섞여 있어](#16-메리츠-일봉과-실전-잔고) 따로 다룹니다. 둘 다 수정주가입니다.

```python
from datetime import datetime, timedelta, timezone

from common import open_kiwoom

KST = timezone(timedelta(hours=9))


def midnight(days_ago):
    today = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((today - timedelta(days=days_ago)).timestamp() * 1000)


with open_kiwoom("1234") as engine:
    candles = engine.fetch_ohlcv(
        "kiwoom", "005930", "1d",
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

자세한 규칙은 [일봉 문서](public-fetch-ohlcv.md)에 있습니다.

## 8. 간단한 알고리즘

최근 5일 평균과 20일 평균을 비교해 신호만 출력합니다. **사용법을 보여 주는
예시이며 투자 조언이 아닙니다.** 주문은 내지 않습니다.

```python
from datetime import datetime, timedelta, timezone

from common import open_kiwoom

KST = timezone(timedelta(hours=9))
today = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)


def average(values):
    return sum(values) / len(values)


with open_kiwoom("1234") as engine:
    candles = engine.fetch_ohlcv(
        "kiwoom", "005930", "1d",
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
from common import open_kiwoom
from ktradelink.diagnostics import diagnose, recovery_hint

with open_kiwoom("1234") as engine:
    try:
        print(engine.fetch_ticker("kiwoom", "005930").last)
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
`allow_account=True`를 직접 넣어야 하고, 키움 실전 계좌는 막혀 있습니다.

```python
import time

from common import open_kiwoom

with open_kiwoom("1234", allow_account=True) as engine:
    cash = engine.fetch_balance("kiwoom")
    print("예수금", cash.deposit, "D+2", cash.deposit_d2)
    print("주문가능", cash.orderable_amount, "출금가능", cash.withdrawable_amount)

    time.sleep(0.5)
    for position in engine.fetch_positions("kiwoom"):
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

from common import open_kiwoom

KST = timezone(timedelta(hours=9))

with open_kiwoom("1234") as engine:
    for bar in engine.fetch_minute_ohlcv("kiwoom", "005930", 5, limit=3):
        start = datetime.fromtimestamp(bar.timestamp / 1000, KST)
        print(f"{start:%m-%d %H:%M}", bar.open, bar.high, bar.low, bar.close, bar.volume)

    time.sleep(0.5)
    markets = engine.load_markets("kiwoom", market="KOSPI")
    print("ETF", sum(row.security_type == "ETF" for row in markets), "개")
```

**분봉**
- 간격은 1, 3, 5, 10, 15, 30, 45, 60분입니다. 가장 최근 한 페이지(확인했을 때 900개)를
  오래된 순서로 줍니다. 더 과거는 `until_date="2026-12-18"`처럼 마지막 날짜를 지정합니다.
- 정규장이 끝난 뒤의 거래도 들어 있습니다. 그래서 분봉 거래량의 합은 일봉 거래량과 다릅니다.
  필요하면 09:00부터 15:30까지만 골라 쓰세요.
- 정규장 거래량을 계산할 때는 1분봉이나 5분봉을 쓰세요. 60분봉은 15시 봉에 정규장 뒤의 거래가 섞이는
  것으로 보입니다. 2026년 12월 21일 삼성전자로 비교했을 때 1분봉과 5분봉의 합은 일봉 거래량과 같았고,
  60분봉은 달랐습니다.
- 거래가 없던 시간의 봉은 빠져 있습니다. 가장 최근 봉은 아직 끝나지 않았을 수 있습니다.

**종목 목록**
- `market`은 `KOSPI`나 `KOSDAQ`입니다. 한 번 받으면 24시간 동안 다시 요청하지 않습니다.
- 키움은 보통주와 우선주를 구분해 주지 않습니다. 이런 종목의 `security_type`은 `None`이고,
  키움이 붙인 구분은 `type_label`에 있습니다.
- 확인했을 때 `KOSDAQ`은 모든 종목의 `security_type`이 `None`이었습니다. 종류로 고르는 것은 `KOSPI`에서만 됩니다.

## 14. 모의 주문

키움 **모의 계좌**에 주문을 냅니다. 아직 실제 모의 서버에서 확인하지 않은 기능입니다.
`allow_account=True`와 `allow_orders=True`를 둘 다 넣어야 하고, 실전 주문은 막혀 있습니다.

아래 예제는 가장 높은 매수 호가에 1주를 주문하고, 남아 있으면 취소합니다.

```python
import time

import ktradelink as kt
from common import open_kiwoom

SYMBOL = "005930"
QUANTITY = 1

with open_kiwoom("1234", allow_account=True, allow_orders=True) as engine:
    price = engine.fetch_order_book("kiwoom", SYMBOL).bids[0].price
    try:
        order = engine.create_order(
            "kiwoom", SYMBOL, "buy", QUANTITY, order_type="limit", price=price,
        )
        print("접수", order.order_id)

        time.sleep(1)
        rows = [row for row in engine.fetch_open_orders("kiwoom", SYMBOL)
                if row.order_id == order.order_id]
        # 내 주문이 정확히 한 줄이고 내용도 맞을 때만, 한 번 취소합니다.
        if (len(rows) == 1 and rows[0].symbol == SYMBOL and rows[0].side == "buy"
                and rows[0].quantity in (None, QUANTITY) and rows[0].price in (None, price)
                and 1 <= rows[0].remaining <= QUANTITY):
            engine.cancel_order("kiwoom", order.order_id, SYMBOL, rows[0].remaining)
            print("취소 접수", rows[0].remaining, "주")
        elif rows:
            print("미체결 내용이 주문과 다릅니다. 증권사 화면에서 확인하세요.")

        time.sleep(1)
        fills = [fill for fill in engine.fetch_fills("kiwoom", SYMBOL)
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
- 정정은 `amend_order("kiwoom", 주문번호, 종목, 수량, price=새가격)`입니다. 정정하면 **새 주문번호**가
  나오니 다음 정정이나 취소에는 새 번호를 쓰세요.
- 주문번호는 앞의 0까지 그대로 쓰는 일곱 자리 문자열입니다. 자릿수가 다르면 보내지 않고
  `invalid_order_id`를 냅니다.
- 같은 주문이 여러 줄로 오거나 내용이 다르면 예제처럼 취소하지 말고 직접 확인하세요.
- 장이 끝난 뒤에는 `broker_paper_market_closed`로 거절됩니다.
- 체결 한 줄이 체결 한 번인지 주문 전체의 합계인지는 키움 문서에 없습니다. 더하기 전에
  직접 확인하세요.

## 15. 메리츠 실전 시세

메리츠는 [모의투자를 제공하지 않습니다](../brokers/meritz-reads-2026-12-22.md). 그래서 **실제 계좌의 키**로 실전 서버에 접속합니다.
KTradeLink가 메리츠에 보내는 것은 토큰 발급과 시세 요청, 그리고 [직접 허용했을 때](#16-메리츠-일봉과-실전-잔고)의 잔고 조회뿐입니다.
주문 기능은 없습니다.
다만 같은 키로 다른 프로그램은 실제 주문을 낼 수 있으니 특히 조심해서 보관하세요.

사용자 폴더에 `.ktradelink/meritz-live` 폴더를 만들고, [메리츠 Open API](https://openapi.imeritz.com/howto-use)에서
발급받은 키를 키움과 같은 이름으로 넣으세요. 이 예제는 계좌 하나만 읽으므로 한 쌍만 두어야 합니다.
메신저나 채팅으로 보내지 말고 저장소 폴더에도 넣지 마세요.

- `<계좌번호>_appkey.txt`: App Key
- `<계좌번호>_secretkey.txt`: App Secret

메리츠는 모든 조회에 이 PC의 MAC 주소(랜카드 고유번호)를 요구합니다. 예제가 Python 표준 기능으로 찾아
넣으므로 따로 준비할 것은 없습니다. 이 값은 메리츠 서버로 전송되고 화면에는 나오지 않습니다.
키 파일과 MAC 주소는 4장의 `common.py`에 있는 `open_meritz`가 읽으므로 같은 폴더에 두고 실행하세요.

```python
import time

import ktradelink as kt
from common import open_meritz

with open_meritz() as engine:
    try:
        ticker = engine.fetch_ticker("meritz", "005930")
        print("현재가", ticker.last, "시가", ticker.open, "고가", ticker.high, "저가", ticker.low)
        time.sleep(0.5)    # 바로 이어서 부르면 호출 간격 제한에 걸립니다.
        book = engine.fetch_order_book("meritz", "005930")
        if book.asks and book.bids:
            print("매도", book.asks[0].price, "매수", book.bids[0].price)
        else:
            print("지금은 한쪽이나 양쪽 호가가 비어 있습니다.")
    except kt.KTradeLinkError as error:
        print("실패", error.stage, error.reason, error.detail)
```

- 메리츠에는 접속하는 프로그램의 이름도 전송됩니다. 정하지 않으면 `python-http-client/3`이라는 일반적인 이름을 씁니다.
  자기 프로그램 이름을 쓰려면 `common.py`에서 `kt.Credentials(*keys, meritz_mac_address=mac, meritz_client_name="my-app/1.0")`처럼
  넣으세요. 영문자, 숫자, `.`, `_`, `-`로 64자까지 쓰고, 첫 글자는 영문자나 숫자여야 합니다. 뒤에 `/버전`을
  32자까지 붙일 수 있습니다. 이름이나 계좌번호 같은
  개인 정보는 넣지 마세요. 실제로 토큰 발급을 확인한 것은 기본 이름뿐입니다.
- 실패하면 `rsp_cd: IGW50024`처럼 메리츠 오류 코드가 함께 나옵니다. 메리츠 안내문은 출력하지 않습니다.
- `broker_answered_with_web_page`는 메리츠가 토큰 발급이나 조회 요청에 웹 페이지로 응답했다는 뜻입니다. 차단이나 점검 안내일 수 있으니
  반복해서 호출하지 말고 메리츠 공지를 확인하세요.
- 호가가 비어 있으면 `asks`나 `bids`가 빈 목록입니다. 2026년 12월 22일 밤에 ETF 두 종목이 그랬습니다.
  값을 쓰기 전에 예제처럼 먼저 확인하세요.
- 장이 끝난 뒤의 `last`와 `low`는 정규장 종가, 저가와 다를 수 있습니다. [5장](#5-현재가)을 보세요.
- 분봉은 없습니다. 메리츠가 날짜 없이 시각만 보내기 때문입니다.

## 16. 메리츠 일봉과 실전 잔고

**실제 계좌의 돈과 보유 종목**을 읽는 예제입니다. 2026년 12월 22일에 조회가 되는 것은 확인했지만,
금액을 증권사 화면과 비교하지는 않았습니다.
`allow_account=True`를 넣어야 잔고를 읽습니다. 일봉만 필요하면 빼세요.

```python
import time
from datetime import datetime, timedelta, timezone

import ktradelink as kt
from common import open_meritz

KST = timezone(timedelta(hours=9))


def midnight(days_ago):
    today = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((today - timedelta(days=days_ago)).timestamp() * 1000)


with open_meritz(allow_account=True) as engine:
    try:
        for bar in engine.fetch_ohlcv(
            "meritz", "005930", "1d", since=midnight(7), until=midnight(0),
            adjustment="adjusted", session="extended",
        ):
            print(bar.session_date, bar.open, bar.high, bar.low, bar.close, bar.volume)

        time.sleep(0.5)
        cash = engine.fetch_balance("meritz")
        print("예수금", cash.deposit, "D+2", cash.deposit_d2)
        print("주문가능", cash.orderable_amount, "출금가능", cash.withdrawable_amount)

        time.sleep(0.5)
        for position in engine.fetch_positions("meritz"):
            print(position.symbol, position.name, position.quantity, "주")
            print("  매입가", position.average_price, "평가손익", position.profit)
    except kt.KTradeLinkError as error:
        print("실패", error.stage, error.reason, error.detail)
```

**일봉**
- `session="extended"`를 꼭 넣어야 합니다. 메리츠의 KRX 일봉에는 정규장이 끝난 뒤의 거래도 들어 있기 때문입니다.
- **오늘 봉의 종가와 저가는 정규장 값과 다를 수 있습니다.** 2026년 12월 22일 밤에 5개 종목을 키움과 비교했더니
  지난 날짜의 가격은 모두 같았고, 오늘 봉만 3개 종목이 달랐습니다. 언제 정규장 값으로 바뀌는지는 아직 모릅니다.
- **거래량은 지난 날짜도 정규장보다 많은 날이 대부분입니다.** 정규장 거래량이 필요하면 [키움 일봉](#7-일봉)을 쓰세요.
- 한 번에 최대 1년까지입니다. 필요한 날짜가 빠졌으면 일부만 주지 않고 `IncompleteMarketData`를 냅니다.
- 메리츠는 일봉 응답에 종목코드를 넣지 않습니다. 그래서 다른 종목의 값인지 대조하지 못합니다.

**잔고와 보유 종목**
- 주문가능금액은 현금만으로 살 수 있는 금액입니다.
- 메리츠는 팔 수 있는 수량을 알려 주지 않습니다. `sellable_quantity`는 항상 `None`입니다.
- **해외 주식은 결과에 없습니다.** 가격이 원화가 아니라서 뺍니다. 해외 주식만 있으면 빈 목록이 나옵니다.
- 나머지 규칙은 [키움 모의 잔고](#12-모의-계좌-잔고)와 같습니다.

## 더 보기

- [여러 증권사를 함께 쓰기](broker-engine.ko.md)
- [비동기 조회](async-engine.ko.md)
- [키 없이 연습하는 시뮬레이터](simulator.md)
- [모의투자 신청과 첫 조회](paper-smoke.md)
- [모든 문서 목록](README.md)
