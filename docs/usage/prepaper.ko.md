# 공식 모의투자 연결 전 점검

이 단계에서는 키 발급이나 증권사 접속이 필요 없다. 저장소 루트에서
[설치 및 점검 안내](paper-smoke.md)에 따라 네이티브 확장을 준비한다.
아래 명령은 전송 옵션 없이 실행한다.

```sh
python tools/check_connection.py --json
python tools/paper_smoke.py --broker kis
python tools/paper_smoke.py --broker kis --book
python tools/paper_smoke.py --broker kiwoom
python tools/paper_smoke.py --broker kiwoom --book
```

성공은 로컬 요청 구성과 디코더 점검 결과다. 한국투자와 키움의 모의 서버에서
인증이나 KRX 시세 수신에 성공했는지는 별도로 검증해야 한다.
LS·DB·토스·메리츠의 모의 경로를 실거래 주소로 대체하지 않는다.

## 실제 연결 전 남은 확인 사항

[증권사 접속 전 SDK 검증 계획](../roadmap/offline-verification.ko.md)에서
키 없이 진행할 작업의 우선순위와 완료 기준을 확인할 수 있다.

[#58](https://github.com/kisbi3/ktradelink/issues/58)의 계좌·주문 모델은
합성 자료를 해석하고 외부에서 보고된 상태를 표현한다. 구독 상태 모델도
소켓을 열지 않는다. [#17](https://github.com/kisbi3/ktradelink/issues/17)의
시세 검증에는 요청한 종목·거래소, 응답 상태, 시각과 환경을 각각 대조할 근거가 필요하다.

| 증권사 | 로컬에서 검사하는 항목 | 추가 근거가 필요한 항목 |
| --- | --- | --- |
| 한국투자 | 명시한 시차와 상대 수명 상한, 요청 종목 코드 | [절대 만료의 시간대와 재발급 시 두 수명 필드의 관계](../brokers/prepaper-wire-2026-12-19.md), 응답 거래소 |
| 키움 | API ID, 종목 코드, [현재가·호가의 절댓값과 0 처리](../decisions/0031-kiwoom-quote-prices.md) | [첫 별도 승인 모의 조회에서 화면 가격과 대조](../brokers/prepaper-wire-2026-12-19.md), 빈 호가 단계의 의미, [웹소켓 경로 충돌](streaming.ko.md) |
| LS | 모의 경로 차단과 합성 응답 검사 | [모의 환경의 REST 경로와 사용 권한](six-brokers.ko.md), 거래소별 응답 출처 |
| DB | 본문으로 보내는 인증 계획, 이전 토큰 확인과 중복 발급 차단 | [동일 토큰 반환 시 남은 수명과 계좌 환경 구분](../decisions/0015-db-toss-candidate-wire.md) |
| 토스 | 프로세스 안의 토큰 발급 순서, 통합 호가의 명시적 선택 | [다른 프로세스에서의 토큰 교체](../decisions/0015-db-toss-candidate-wire.md), 시세 출처와 시각 |
| 메리츠 | 명시적 단말 정보와 상태 코드 확인 | [단말 등록 요건, 종목·시장별 응답과 권한](../brokers/meritz-ticker-2026-12-19.md) |

계약이 불확실한 경우에는 공식 자료나 승인된 비식별 예시로 먼저 확인한다.
실제 인증, 시세 전송, 계좌 접근 및 주문은 각각 별도 승인 범위다.

## 엔진 상태와 종목

```python
from ktradelink import Credentials
from ktradelink.engine import BrokerEngine

with BrokerEngine(environment="paper") as engine:
    engine.add_broker("kiwoom", credentials=Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET"))
    state = engine.status("kiwoom")
    assert not state.network_enabled and not state.token_reusable
```

- `network_enabled`는 등록한 전송 설정이다. 접속 여부는 확인하지 않는다.
- `token_reusable`은 같은 세션의 자격증명 세대와 만료 여유 60초,
  시스템 시각 및 단조 시계를 기준으로 판정한다. 상태를 읽어도 토큰 발급,
  갱신 또는 폐기가 일어나지 않는다. 서버에서 취소된 토큰까지 판별할 수는 없다.
- 같은 환경과 증권사의 반복 조회에는 하나의 엔진을 유지한다. 종목 목록의
  `Listing`으로 조회할 때는 `engine.fetch_listing_ticker(listing)`을 사용한다.
  별도 근거로 지정한 거래소가 있어야 한다. KOSPI나 KOSDAQ만으로 거래소를
  결정하지 않는다. 환경 불일치, 거래소 누락, 미지원 거래소는 전송 전에 거부한다.

## 여러 엔진의 요청 간격

부모에서 `from ktradelink.engine import SharedRequestBudget`으로 불러와
`budget = SharedRequestBudget()`을 한 번 만든다. 같은 호스트에서 자식 프로세스를
시작할 때 이 객체만 전달하고, 자식마다 별도로
`BrokerEngine(environment="paper", request_budget=budget)`을 만든다.
직접 클라이언트를 생성한다면 `connect`에 `rate_limit=True`도 지정한다.
프로세스를 시작하는 코드는 `if __name__ == "__main__":` 아래에 둔다.

같은 예산을 전달받은 클라이언트끼리 증권사·환경·요청 그룹별로 전송 시각을
조정한다. 키가 달라도 같은 그룹이면 제한을 함께 받는다. 예산이 없는 다른
프로그램에는 적용되지 않는다. 토큰, 키, 클라이언트는 공유하지 않는다.

토큰 요청은 전송 간격이 지나도 앞선 작업이 응답 처리와 연결 정리를 마쳐야
다시 보낼 수 있다. 두 엔진이 동시에 사전 검사를 통과하더라도 전송 직전에
다시 확인한다. 거절된 쪽은 기다리거나 재시도하지 않는다. 이때
`stage=token`, `code=local_rate_limit`, `delivery=not_sent`는 거절된 요청에만
해당한다. 먼저 보낸 요청의 처리 결과는 별도로 확인해야 한다.

호출 시간이 초과되거나 비동기 대기가 취소돼도 작업이 계속되면 같은 그룹의
추가 발급은 차단된다. 시세 요청과 다른 환경의 전송 간격은 그대로 유지된다.
프로세스가 잠금 중 비정상 종료되면
[복구 조건](../decisions/0028-prepaper-controls.md)을 따른다.

### 전송 간격을 예약하는 동안 인증 상태가 바뀐 경우

요청 간격을 제한하면 TLS 연결 직후와 전송 간격을 예약한 직후에 인증
상태를 확인한다. 시세 요청은 준비할 때 사용한 토큰이 여전히 유효하고
캐시에 그대로 있는지도 확인한다. 예약 중 클라이언트가 닫혔거나 토큰이
폐기·교체·만료됐다면 해당 HTTP 요청은 보내지 않는다.

예약 전에 확인에 실패하면 간격을 차감하지 않는다. 예약 후 최종 확인에
실패하면 해당 요청은 `delivery=not_sent`로 끝나지만 이미 예약한 간격은
유지한다. 예를 들어 토큰을 먼저 발급받은 뒤 시세 요청에서 실패했다면
`not_sent`는 시세 요청에만 해당한다. 자동 재시도는 없다. 최종 확인을
통과해 전송이 시작된 요청까지 `close()`가 취소한다고 가정하면 안 된다.

### 시세 요청이 인증 거부로 끝난 경우

HTTP 401이나 [메리츠의 토큰 거부 코드](../brokers/meritz-ticker-2026-12-19.md)를
확인한 뒤 연결을 정리하다가 호출이 중단돼도 해당 요청에서 사용한 토큰만
로컬 캐시에서 제거한다. 중간에 새로 발급받은 토큰은 값이 같아도 유지한다.
HTTP 403이나 429만으로는 토큰을 제거하지 않는다. 자동 재시도는 없다.

시간 제한이 있는 동기 호출에서 취소가 먼저 확정되면 이후에 작업 스레드가
확인한 응답은 캐시를 바꾸지 않는다. [비동기 대기 취소](async-engine.ko.md)
후에는 동기 호출이 계속 진행될 수 있다.

### 개별 클라이언트 종료

`client.close()`가 로컬 저장소를 정리하는 동안 같은 스레드에서 다시
호출되면 처음 호출이 정리를 마친다. 정리 중 예외가 발생해도 클라이언트는
닫힌 상태로 남는다. 같은 객체에서 `close()`를 다시 호출해 정리를 마칠 수 있다.

토큰 응답을 받은 뒤 저장하는 도중에 종료되면 해당 토큰을 캐시에 남기지
않고 시세 요청도 보내지 않는다. 이때 `ClientClosed`의 `stage="token"`과
`delivery="response_received"`는 이미 받은 토큰 응답을 가리킨다.
로컬 정리로 증권사에서 발급한 토큰을 취소할 수는 없다.

### 자식 프로세스에서 인증 상태 다루기

가능하면 `multiprocessing.get_context("spawn")`으로 작업 프로세스를 먼저
시작하고 각 프로세스 안에서 엔진을 만든다. `fork`로 복사된 부모 클라이언트는
자식에서 즉시 `closed=True`로 표시된다. 부모가 요청을 처리하는 도중에
프로세스를 복제하거나, 진행 중인 요청을 자식에서 이어서 실행하지 않는다.

자식은 부모의 토큰 발급 작업이나 대기 중인 전송을 이어받지 않는다.
DB 중복 발급 검사에는 복제 시점까지 관찰한 이력이 남는다. 이후 부모와
자식의 발급 이력은 서로 보이지 않는다. `SharedRequestBudget`을 공유해도
토큰의 교체나 폐기는 전파되지 않는다. 같은 인증 정보의 토큰 발급은 한
프로세스가 담당해야 한다.
[프로세스별 인증 상태 관리](../decisions/0028-prepaper-controls.md#process-ownership-after-fork)

## 실패 원인별 확인 사항

`ktradelink.diagnostics.recovery_hint(diagnose(error))`와 점검 도구의
`next`는 고정된 확인 항목만 제공한다. 자동 재요청은 없다.

| 표시 | 확인할 사항 |
| --- | --- |
| `verify_delivery_before_retry` | 전송 여부가 불분명하다. 재시도 전에 처리 여부를 확인한다. |
| `check_registered_ip`, `check_environment` | 등록 IP와 모의투자 전용 자격증명·환경을 점검한다. |
| `check_token_contract` | 한국투자 절대 만료 시각의 기준 시간대를 확인한다. 유효 기간도 주어지면 더 이른 한도를 적용한다. |
| `review_failure` | `quote_rejected_by_decoder`라면 필드와 오류 종류를 확인한다. 키움 현재가 0은 거부하고 시가·고가·저가의 0은 `None`이다. 호가는 [끝에 연속된 0/0 단계만 제외](../decisions/0032-kiwoom-book-tails.md)한다. |
| `check_request_budget` | 같은 그룹의 요청 간격과 다른 프로세스의 사용 여부를 점검한다. |

[한국투자·키움 공식 자료와 미확인 항목](../brokers/prepaper-wire-2026-12-19.md)

## 로컬 경로 선택 비용

Python 3.12.16에서 `tools/benchmark_routes.py`를 같은 호스트의 별도
프로세스로 변경 전후 번갈아 세 번씩 실행했다. 각 실행은 준비 50회 후
2,000회씩 7회 측정했다. 표는 실행별 중앙값 세 개의 중앙값이며 한 묶음 기준이다.
기준 버전은 `bcd4df483842aea36c26e0b7ba0a4bdfe40b6492`다.
같은 스크립트의 `PYTHONPATH`를 각 버전의 `src`로 지정해 재현한다.

| 전송을 끈 설정 | 변경 전 | 변경 후 | 감소율 |
| --- | ---: | ---: | ---: |
| paper 2개사 | 37.45 µs | 9.43 µs | 74.8% |
| live 6개사 | 89.90 µs | 14.91 µs | 83.4% |

각 증권사의 현재가 클라이언트 선택, 잠금과 환경 검사를 포함한다. 인증,
HTTPS, 응답 디코딩은 측정에서 제외했다. 실제 시세 조회 지연은 미측정이다.
