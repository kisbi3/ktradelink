# 6개 증권사에서 같은 코드로 시세 읽기

[설치와 오프라인 점검](preflight.ko.md)을 마치면 다음 코드를 실행할 수 있습니다.
기본 예제는 네이티브 모듈 계약 버전 7으로 합성 응답을 읽습니다. API 키, 계좌,
MAC 주소가 필요 없으며 네트워크를 사용하지 않습니다.

```python
from ktradelink import simulation

for broker in ("kis", "kiwoom", "ls", "db", "toss", "meritz"):
    with simulation.connect(broker) as client:
        quote = client.fetch_ticker("005930")
        print(client.environment, quote.broker, quote.symbol, quote.last)
        assert quote.info["ktradelink_environment"] == "simulation"
        assert not client.network_enabled
```

여섯 줄에 표시되는 71000은 고정된 예시 가격입니다. 기본 예제에는 005930의
현재가 한 건만 있습니다. 실제 시장의 가격이나 거래 가능 여부를 나타내지 않습니다.

## 연결 범위

| 증권사 | 로컬 재생 | 실전 설정의 현재가 | 공식 모의투자 설정의 현재가 |
| --- | --- | --- | --- |
| 한국투자증권 | 가능 | 후보 | 후보 |
| 키움증권 REST | 가능 | 후보 | 후보 |
| LS증권 | 가능 | 후보 | REST 경로 확인 전까지 차단 |
| DB증권 | 가능 | 후보, 키 및 이전 토큰 확인 필요 | 요청 입력값만 준비 가능 |
| 토스증권 | 가능 | 후보 | 모의 서버 근거 부족으로 차단 |
| 메리츠증권 | 가능 | 후보, 명시적 단말 정보 필요 | 공식 모의계좌 미제공 |

‘후보’는 공식 자료를 근거로 코드를 구현하고 가짜 응답으로 검사한 단계입니다.
실제 접속은 [키움 모의투자 조회 몇 건](../brokers/kiwoom-paper-reads-2026-12-22.md)만
확인했습니다. [공식 모의투자 사전 점검](paper-smoke.md)과
[증권사별 근거](../brokers/paper-readiness-2026-12-19.md)를 참고하세요.
일반 `ktradelink.connect`는 모의 경로가 없으면 중단합니다. 로컬 재생이나
실전 서버로 자동 전환하지 않습니다.

메리츠 실전 설정은 [현재가](../brokers/meritz-ticker-2026-12-19.md),
[호가, 일봉, 잔고](../brokers/meritz-reads-2026-12-22.md)가 지원 후보입니다. [사용 예제](guide.ko.md#15-메리츠-실전-시세)를 참고하세요.
네트워크 사용을 별도로 승인한 경우에만 `Credentials`의 `meritz_mac_address`에
해당 단말 주소를 대문자 16진수 12자리로 직접 전달합니다. 이 값은 메리츠
조회 요청 헤더에 전송됩니다. 자동 수집하지 않으며 다른 증권사에서는 거부됩니다.
키와 단말 정보는 채팅, 코드, 로그 또는 명령행 인수에 남기지 마세요.

## 내 데이터로 한 단계씩 재생하기

직접 만든 `Frame`은 네이티브 모듈이 없어도 사용할 수 있습니다. 각 프레임에
그 시점에 공개해도 되는 데이터만 담으세요. 아래 예제는 두 번째 프레임으로
이동한 뒤에도 첫 번째 가격의 소수점 자릿수가 그대로 유지되는지 검사합니다.

```python
from decimal import Decimal
from ktradelink import simulation
from ktradelink.models import Ticker

frames = tuple(
    simulation.Frame(tickers=(Ticker("005930", "KRX", "ls", Decimal(value)),))
    for value in ("71000.00", "71100.00")
)
with simulation.connect("ls", frames=frames) as client:
    first = client.fetch_ticker("005930")
    assert client.fetch_ticker("005930") == first
    assert client.advance()
    assert client.fetch_ticker("005930").last == Decimal("71100")
    assert str(first.last) == "71000.00"
    assert not client.advance()
```

| 프레임 입력 | 조회 메서드 | 범위 |
| --- | --- | --- |
| `tickers` | `fetch_ticker` | KRX 현재가 |
| `books` | `fetch_order_book` | 토스는 `venue="BROKER_COMPOSITE"` 명시, 나머지는 KRX |
| `candles` | `fetch_ohlcv` | 정규장 일봉, `raw`와 `adjusted` 구분, UTC 밀리초 구간 `[since, until)` |
| `markets` | `load_markets` | KOSPI 또는 KOSDAQ 지정 |

각 입력은 동일 증권사의 기존 모델을 담은 튜플입니다. 프레임은 통째로 교체됩니다.
현재 프레임에 없는 종목이나 필요한 일봉은 `IncompleteMarketData`로 알려 줍니다.
해당 거래일에 알 수 없었던 미래 정보를 프레임에 넣지 않도록 주의하세요.
일봉은 서울 자정 기준이며 휴장일 처리는 SDK 달력을 따릅니다. 가격 모델에는
로컬 재생 표시가 붙습니다. `Market`은 별도 표시 필드가 없어 클라이언트의
`environment`를 함께 보관해야 합니다. 로컬 재생에는 주문·체결·잔고 계산이 없습니다.
인증 실패나 시간 초과를 재현하려면 [장애 시뮬레이터](simulator.md)를 사용하세요.
