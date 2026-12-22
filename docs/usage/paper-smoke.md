# KIS·키움 모의투자 시세 연결 전 점검

[점검 도구](../../tools/paper_smoke.py)는 KIS와 키움 REST의 모의투자
현재가 또는 호가 중 한 가지를 [통합 엔진](broker-engine.ko.md)으로 조회합니다. 종목은 `005930`, 요청 시장은 `KRX`로 고정합니다.
기본 실행은 로컬에서 끝납니다. 실전 서버 전환, 계좌 조회, 주문, 자동 재시도
기능은 없습니다. [증권사별 근거](../brokers/paper-readiness-2026-12-19.md)에서
다른 증권사의 모의투자 경로가 차단된 이유를 확인할 수 있습니다.

## 1. 인증 정보 없이 먼저 확인하기

[설치 안내](preflight.ko.md)에 따라 같은 소스의 Python 패키지와 네이티브
모듈을 설치한 후 저장소 루트에서 실행합니다.

```bash
python tools/paper_smoke.py --broker kis
python tools/paper_smoke.py --broker kiwoom
python tools/paper_smoke.py --broker kis --book
python tools/paper_smoke.py --broker kiwoom --book
```

위 명령은 앱 키나 환경변수를 읽지 않고 소켓을 열지 않습니다. SDK의 모의투자
기능 목록, 인증·시세 요청의 주소와 경로, 종목과 시장 선택값을 대조합니다.
설치한 디코더에 합성 응답을 넣어 변환 결과도 검사합니다.

`dry_run broker=kiwoom environment=paper method=fetch_ticker route=ok decoder=ok sent=no`가
표시되면 로컬 검사를 통과했습니다. 실제 접속 권한과 응답은 미검증 상태입니다.
`native_decoder_unavailable`이면 현재 가상환경에서 네이티브 모듈을 다시
빌드합니다. `paper_route_mismatch`이면 전송을 중지하고 SDK 버전과 공식 자료를
대조합니다.

`--book`은 현재가 대신 호가를 선택합니다. 요청 경로와 TR, 종목·시장
선택값을 확인하고, 응답을 검증한 뒤 매수와 매도 각 첫 단계만 반환하도록
설정합니다. 실제 응답의 종목·시장·시각을 독립적으로 증명하지는 않습니다.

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

## 3. 별도 승인을 받은 경우에만 전송하기

모의투자도 실제 인증과 외부 통신을 수반합니다. 선택한 증권사의 **모의투자
토큰 발급 최대 1회와 선택한 시세 요청 최대 1회**에 대한 별도 승인이 필요합니다.
여기서 확인 문구를 입력해도 승인 자체를 대신할 수 없습니다. 실전 키를
입력하지 마세요. 도구는 키가 어느 환경에서 발급됐는지 판별할 수 없습니다.

1. 승인받은 증권사의 기본 명령에 `--send-paper`를 추가합니다. CI 및 입출력을
   리디렉션한 환경에서는 전송을 차단합니다. 개인 단말의 대화형 터미널을 사용합니다.
2. KIS는 토큰 만료 시각의 시간대를 먼저 확인한 뒤
   `--kis-expiry-offset=±HH:MM`도 지정합니다. 부호와 두 자리 시·분을
   명시합니다. 도구는 `-12:00`부터 `+14:00`까지 허용하며 UTC는 `+00:00`으로
   입력합니다. 공식 예제만으로는 시간대를 확정할 수 없어 기본값이 없습니다.
   확인할 수 없다면 전송하지 마세요. 키움에는 이 옵션을 사용할 수 없습니다.
3. 현재가는 `SEND PAPER kis 005930` 또는 `SEND PAPER kiwoom 005930`입니다.
   호가는 `READ PAPER BOOK kis 005930` 또는 `READ PAPER BOOK kiwoom 005930`입니다.
   화면의 문구를 정확히 입력합니다. 그 뒤 숨김 프롬프트에 모의투자 앱 키와 시크릿을 각각
   입력합니다. 숨김 입력을 제공할 수 없으면 중단합니다. 명령행, 환경변수,
   프로젝트 파일, 채팅이나 이슈에 인증 정보를 넣지 마세요.

키움 모의 호가 조회를 승인한 경우의 명령입니다. 계좌번호 입력은 없습니다.

```bash
python tools/paper_smoke.py --broker kiwoom --book --send-paper
```

SDK는 한 클라이언트의 요청 간격을 제한하고 인증과 시세 조회에 10초의
공통 제한시간을 적용합니다. 다른 프로세스의 사용량은 알 수 없습니다.
같은 키로 동시에 실행하지 마세요. 종료하면 클라이언트가 키와 토큰 참조를
버립니다. 증권사가 이미 발급한 토큰은 만료 전까지 유효할 수 있습니다.

가급적 정규 거래 시간에 점검하세요. KIS는 실행할 때마다 토큰을 요청합니다.
[한국투자 안내](https://github.com/koreainvestment/open-trading-api/blob/3a9be59a3ed8745720dc3aa9d584bdf3b7830362/README.md#L390)의
분당 1회 발급 제한을 고려해 현재가와 호가를 연달아 확인할 때도 **1분을 넘겨서**
다음 점검을 시작하세요. 다른 프로세스에서 발급한 경우도 고려하세요.

## 4. 결과 읽기

| 결과 | 의미 |
| --- | --- |
| 종료 코드 0, `dry_run` | 로컬 점검 완료, 외부 전송 없음 |
| 종료 코드 0, `passed`와 `book_contract=ok` | 호가 모델의 증권사·요청 종목·시장과 양쪽 깊이 확인 |
| 종료 코드 0, `passed`와 `ticker_contract=ok` | SDK가 반환한 Ticker의 증권사·종목·요청 시장과 양수 Decimal 가격을 확인 |
| 종료 코드 1 | 경로·디코더 검사, 호출 또는 응답 검증 실패, 혹은 실행 중단 |
| 종료 코드 2 | 잘못된 옵션, 대화형 입력 조건 불충족 또는 확인 문구 불일치 |

실패한 요청의 응답을 받으면 이 도구에만 `http=500`처럼 HTTP 상태가 표시됩니다.
응답 최상위의 `msg_cd`, `return_code`, `error_code` 중 해당 증권사에서
사용하는 짧은 코드가 하나이고 인증 정보와 겹치지 않으면 `native`도 표시합니다.
키움은 `return_code`에 일반 코드 3을 넣고 실제 코드를 `return_msg` 안에
`[8030:...]`처럼 적기도 합니다([공식 클라이언트](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/errors.py#L8-L11)).
이때는 첫 번째 대괄호의 숫자만 덧붙여 `native=3[8030]`으로 표시합니다.
메시지와 응답 본문은 출력하지 않습니다. `check_broker_status`가 나오면
해당 코드와 증권사 공지를 확인하세요. `check_response_source`가 나오면
요청 경로와 응답 형식을 확인하세요. 어느 경우에도 자동 재시도하지 않습니다.

`passed`는 특정 요청 한 건에 대한 결과입니다. 독립적인 거래소 출처, 시세
지연, 실전 환경 동작과 재배포 권리까지 검증하지 않습니다. 결과에는 인증 정보,
URL, 응답 본문, 원본 예외를 출력하지 않습니다. 가격은 `--show-price`를
지정했을 때만 출력합니다.

오류는 `stage`에 표시된 요청 기준으로 해석합니다. `quote`가 `not_sent`여도
인증은 이미 끝났을 수 있습니다. `may_have_been_sent` 또는 `unknown`이면
도달 여부를 알 수 없습니다. `response_received`는 응답을 받았지만 SDK가
거부했다는 뜻입니다. 자동 재실행하지 마세요.

`quote_api_id_mismatch`는 응답 API 식별자 불일치, `quote_symbol_unverified`는
종목 확인 실패입니다. 요청값으로 응답을 채우지 마세요.

키움은 [ADR 0031](../decisions/0031-kiwoom-quote-prices.md)에 따라 현재가·시가·고가·저가와
매수·매도 각 10단계 호가에 붙은 부호 하나를 제거합니다. 예를 들어
`-72000`은 `72000`으로 읽습니다. 부호와 관계없이 시가·고가·저가의 0은
`None`입니다. 현재가 0, 잔량이 있는 0원 호가, 중간 빈 단계, 중복 부호는
`quote_rejected_by_decoder`로 거부합니다. [키움 호가 규칙](../decisions/0032-kiwoom-book-tails.md)에
따라 끝에 연속된 가격·수량 0인 단계는 양쪽에서 각각 제외합니다. SDK는 빈 호가도
반환할 수 있지만 이 도구는 양쪽 최우선 호가가 모두 있어야 성공으로 표시합니다.
네이티브 모듈을 다시 빌드하세요. 합성 응답 검사에 통과해야 토큰을 요청할 수 있습니다.

### 키움 가격을 증권사 화면과 대조하기

`passed`만으로는 가격이 맞는지 알 수 없습니다. 첫 키움 모의 조회를 별도로
승인받으면 `--show-price`를 추가해 SDK가 읽은 가격을 터미널에 표시하세요.
이 옵션은 `--send-paper`와 함께만 쓸 수 있고 요청을 추가하지 않습니다.

```bash
python tools/paper_smoke.py --broker kiwoom --send-paper --show-price
```

현재가는 `price last=... open=... high=... low=...`, 호가는
`price best_bid=... best_ask=...` 형식입니다. 응답에 없거나 0인 시가·고가·저가는
`none`으로 표시합니다. 표시할 값이 앱 키, 시크릿이나 토큰과 겹치면 가격을 모두
숨기고 `price hidden=credential_overlap`을 출력합니다.

1. 증권사 앱이나 HTS에서 `005930`의 **KRX** 시세 화면을 먼저 열어 둡니다.
   통합 시세나 NXT 시세는 다를 수 있습니다.
2. 장중에 바뀌지 않는 시가를 먼저 비교합니다. 그다음 고가와 저가를 봅니다.
   현재가와 호가는 그 사이에 움직일 수 있어 몇 호가 차이는 불일치로 보지 않습니다.
3. 전일보다 하락한 가격이 하나라도 있는 날에 비교해야 `-` 부호 처리를 확인할
   수 있습니다. 이 도구는 원본 부호를 표시하지 않습니다.
4. 이슈에는 가격 대신 일치 여부와 조회 시각만 남깁니다.
