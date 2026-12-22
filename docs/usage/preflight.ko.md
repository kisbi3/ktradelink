# 첫 연결 전 오프라인 점검

이 절차에는 증권사 키나 계좌가 필요 없습니다. [통합 엔진](broker-engine.ko.md)이 합성 토큰과 시세를
처리하는지 확인합니다. 실제 접속 권한, 시세 출처와 이용 자격은 검증하지 않습니다.

이전 버전을 설치했다면 네이티브 모듈을 계약 버전 7으로 다시 빌드하세요.
[모의투자 사전 점검](paper-smoke.md)은 한국투자증권과 키움증권에 한해
모의 서버 주소와 디코더를 점검합니다. [6개사 시뮬레이터](simulator.md)로
인증 거절이나 응답 지연을 재현하고 [벤치마크](benchmarks.md)로 로컬 처리 시간을
측정할 수 있습니다. 세 도구 모두 기본 실행 시 증권사에 접속하지 않습니다.


## 설치와 실행

저장소 루트에서 Python 3.11 이상의 가상환경을 활성화하세요. 네이티브 빌드에는
저장소의 `rust-toolchain.toml`을 읽는 rustup과 C 빌드 도구가 필요합니다.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]" "maturin==1.16.0"
python -m maturin develop --locked --release --manifest-path bindings/python/Cargo.toml
python tools/check_connection.py
python tools/check_connection.py --broker kiwoom --environment paper --json
```

Windows PowerShell에서는 활성화 명령으로 `.venv\Scripts\Activate.ps1`을 사용합니다.
설치 후 `python -m pytest -q tests/test_offline_guides.py`로 문서 예제
8개를 확인할 수 있습니다. 네이티브 모듈이 없으면 기본 6개사 현재가 재생
예제 한 건만 건너뜁니다. 해당 예제에서는 여섯 줄 모두 첫 열이
`simulation`이고 마지막 두 열이 `005930 71000`입니다. 나머지 예제는
네트워크 차단과 모델 상태를 단언문으로 검사합니다.

`python tools/check_connection.py --json > preflight.jsonl`로 각 조합의 결과만
남길 수 있습니다. 원본 요청이나 응답은 기록하지 않습니다. 도구는 별도 프로세스로
실행하세요. CLI는 소켓을 차단합니다. 각 점검용 클라이언트에는 전용 가짜 HTTPS 연결을
사용합니다. 시간 제한을 넘긴 작업도 이 연결만 사용합니다. 시스템 시각을 기준으로
합성 만료 시각을 만들며 다른 클라이언트의 시계와 토큰 이력은 변경하지 않습니다.
`live`와 `paper`는 합성 시나리오 선택값입니다.

예상 주소와 요청은 SDK의 경로 생성기와 독립적으로 고정했습니다. 토큰 발급과
현재가 조회에서 도구가 가짜 HTTPS 연결에 전달된 호스트·포트, 인증서 및
호스트 이름 검증 설정, HTTP 메서드, 쿼리를 포함한 경로, 헤더와 본문을 대조합니다.
서로 다른 합성 키·시크릿·토큰을 사용하므로 필드가 뒤바뀌어도 실패합니다.
이 검사는 SDK가 구성한 요청에 한정됩니다. 실제 TLS 연결이나 서버의 수락 여부는
확인하지 않습니다.

검사 기준은 [인증·시세 요청 기록](../brokers/six-broker-quote-request-auth.md),
[DB·토스 결정](../decisions/0015-db-toss-candidate-wire.md),
[메리츠 현재가](../brokers/meritz-ticker-2026-12-19.md),
[한국투자·키움 보완 내역](../brokers/prepaper-wire-2026-12-19.md)과
[모의투자 경로](../brokers/paper-readiness-2026-12-19.md)를 따릅니다.

| 결과 | 의미 | 다음 확인 |
| --- | --- | --- |
| `pass` | 공개 `connect`와 `fetch_ticker`가 합성 토큰 1회와 시세 1회를 처리 | 종목, 가격 정밀도, 거래량 0과 결측을 검사한 결과 |
| `blocked` | 지원 후보가 아닌 환경 | 실전 환경으로 자동 전환하지 않음 |
| `failed` | 검증 실패 | `category`, `stage`, `delivery`, `code` 확인 |

`category=contract`이면 `stage`로 토큰과 시세 단계를 구분합니다.
`origin_mismatch`는 서버 주소나 포트, `target_mismatch`는 HTTP 메서드나
쿼리를 포함한 경로, `headers_mismatch`와 `body_mismatch`는 각각 헤더와 본문을
점검하세요. 오류에는 값이 포함되지 않습니다.

전체 실행의 예상 결과는 8개 통과와 4개 차단입니다. KIS와 키움은 두 환경,
LS·DB·토스·메리츠는 실전 설정의 합성 응답만 통과합니다.
[로컬 시세 재생](six-brokers.ko.md)은 6개사 모두 사용할 수 있습니다.
하나 이상 통과하고 실패가 없으면 종료 코드 0, 실패가 있으면 1, 차단된 조합만
선택하거나 옵션을 잘못 입력하면 2입니다. `native_decoder_unavailable`이면
현재 Python 환경에서 같은 소스의 네이티브 모듈을 다시 빌드하세요.

## API와 오류 확인

다음 예제는 네트워크가 꺼진 기본값을 유지합니다. 실제 키를 대입할 필요가 없습니다.

```python
import ktradelink as kt
from ktradelink.diagnostics import diagnose

with kt.connect(
    "kiwoom", environment="paper",
    credentials=kt.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET"),
    rate_limit=True, timeout_ms=3000, deadline_ms=8000,
) as client:
    assert not client.network_enabled
    try:
        client.fetch_ticker("005930")
    except kt.NetworkDisabled as error:
        report = diagnose(error)
        assert report.category == "network_disabled"
        assert report.delivery == "not_sent"
    else:
        raise AssertionError("network gate missing")
```

`rate_limit=True`는 한 클라이언트에서만 요청 간격을 검사합니다.
`timeout_ms`는 소켓 작업 한 번, `deadline_ms`는 토큰과 시세를 합한 호출 한 번에
적용됩니다. 전체 제한시간은 선택 사항입니다. 전송 전 차단과 전송 결과 불명은
다릅니다. `may_have_been_sent`라면 자동으로 다시 보내지 마세요.
`quote` 단계가 미전송이어도 토큰은 발급됐을 수 있습니다.
오류를 공유할 때는 `diagnose(error)`의 분류만 사용하고 예외 원문, 상세 메시지,
요청 헤더나 응답 본문을 붙이지 마세요.

응답을 받았더라도 본문 길이가 맞지 않거나 길이 헤더가 중복되면 토큰과 시세를
채택하지 않습니다. `response_body_read_failed`는 본문을 읽거나 검증하지 못했다는
뜻입니다. `response_body_exceeds_library_limit`는 선언한 길이나 수신량이 SDK의
1 MiB 한도를 넘었다는 뜻입니다. 오류 본문을 신뢰할 수 없으면 HTTP 상태에 따른
분류만 남깁니다. [응답 본문 검사 기준](../decisions/0009-opt-in-credential-https-foundation.md#response-body-checks-for-17)

## 종목 검색

`MarketCatalog.from_markets`는 기존 `load_markets`의 결과를 받아 로컬에서
검색합니다. 현재 공개 목록 조회 후보는 토스 실전 설정의 KOSPI·KOSDAQ입니다.
아래 예제는 합성 데이터를 사용합니다.

```python
from ktradelink.catalog import Listing, MarketCatalog
from ktradelink.models import Market

row = Market("toss", "KOSDAQ", "0101N0", "가상종목", "ETF", False, "KR0000000000")
catalog = MarketCatalog.from_markets([row], environment="live")
listing = catalog.lookup("0101N0", broker="toss", environment="live", market="KOSDAQ")
assert listing is not None and listing.details == row and listing.venue is None
assert catalog.lookup("0101N0", broker="toss", environment="live",
                      market="KOSDAQ", venue="NXT") is None

# 독립적인 출처에서 장소가 확인됐다고 가정한 합성 예시
sample = MarketCatalog([
    Listing("kis", "paper", "KOSPI", "005930", venue="KRX"),
    Listing("kiwoom", "paper", "KOSPI", "005930"),
])
assert len(sample.find("005930")) == 2
```

같은 코드의 출처별 결과를 보려면 `find`, 정확한 한 건을 찾으려면 `lookup`을
사용합니다. 거래 장소를 생략하면 장소가 미상인 레코드만 일치합니다.
KOSPI·KOSDAQ은 상장시장입니다. KRX·NXT·BROKER_COMPOSITE는 서로 다른 시세
범위이며 목록만으로 추정하지 않습니다. 누락은 해당 목록에 없다는 의미입니다.
중복 키와 상세 정보의 출처 불일치는 오류로 처리합니다.

## 다음 검증 단계

별도 승인이 있으면 첫 검증 범위는 키움 모의 환경에서 토큰 발급 최대 1회와
`005930` 현재가 조회 1회입니다. 승인된 환경과 종목, 성공 코드 및 자료형,
부호와 결측, 응답이 직접 증명하는 필드만 확인합니다. 예외가 발생하면 중단합니다.
실전 전환, 계좌 조회와 주문은 포함하지 않습니다. 이 도구에는 실제 접속 옵션이 없습니다.

[공개 API 개요](README.md) · [호출 간격과 제한시간](market-data-controls.md) ·
[일봉 범위와 휴장일](public-fetch-ohlcv.md)
