# 증권사 접속 전 SDK 검증 계획

**네이티브 버전 오류 처리와 값 모델 명세는 [#77](https://github.com/kisbi3/ktradelink/pull/77)에서
수정했다.** 아래 P0~P2 표는 최초 계획과 당시 재현 근거를 보존한다.
후속 검증에는 키 없이 실행한 예제, 모의 전송, 설치와 부하 측정을 사용했다.

이 계획은 [PR #75](https://github.com/kisbi3/ktradelink/pull/75)를 병합한
[`main`의 `0b35c08`](https://github.com/kisbi3/ktradelink/commit/0b35c0804ec5c7799767a11de660560097327d4d)을
기준으로 한다. P0부터 P2까지는 권장 작업 순서다. 이슈의 결함 심각도와는
구분한다. 최신 구현 상태는 [SDK 준비 #58](https://github.com/kisbi3/ktradelink/issues/58)과
[인증·시세 검증 #17](https://github.com/kisbi3/ktradelink/issues/17)에서 추적한다.

## 병합으로 확보한 근거와 남은 확인 사항

| 이슈 | 확인한 근거 | 추가로 필요한 근거 |
| --- | --- | --- |
| [#9](https://github.com/kisbi3/ktradelink/issues/9) · [#14](https://github.com/kisbi3/ktradelink/issues/14) | [#50](https://github.com/kisbi3/ktradelink/pull/50)의 날짜 경계·시간대, [#77](https://github.com/kisbi3/ktradelink/pull/77)의 모델·문자열·버전 검사, [#78](https://github.com/kisbi3/ktradelink/pull/78)의 소스 재빌드와 설치 검사 | 매매 정지일 가격은 증권사별 응답 근거가 필요하다. 네이티브 설명에 결합 문자를 쓸 때는 [허용 규칙](../decisions/0005-rust-core-python-foundation.md)을 확인한다. |
| [#3](https://github.com/kisbi3/ktradelink/issues/3) · [#12](https://github.com/kisbi3/ktradelink/issues/12) | [#77](https://github.com/kisbi3/ktradelink/pull/77)의 출력 검사, [#75](https://github.com/kisbi3/ktradelink/pull/75)의 현재가 측정, [#78](https://github.com/kisbi3/ktradelink/pull/78)의 [CI 정책](../contributing/offline-ci.md)과 [호가 부하 측정](../usage/benchmarks.md#synthetic-book-bursts-on-windows) | 저장소 보호 설정과 별도 TLS·전송 비용은 이 검사로 확인할 수 없다. |
| [#17](https://github.com/kisbi3/ktradelink/issues/17) · [#56](https://github.com/kisbi3/ktradelink/issues/56) | [#57](https://github.com/kisbi3/ktradelink/pull/57)의 조회 엔진, [#65](https://github.com/kisbi3/ktradelink/pull/65)의 응답 길이, [#67](https://github.com/kisbi3/ktradelink/pull/67)의 거부 응답 검증, [#78](https://github.com/kisbi3/ktradelink/pull/78)의 동기·비동기 비교 | 합성 결과로 실제 계좌별 권한과 인증 동작을 판단할 수 없다. |
| [#58](https://github.com/kisbi3/ktradelink/issues/58) | [#69](https://github.com/kisbi3/ktradelink/pull/69)의 계좌 페이지, [#70](https://github.com/kisbi3/ktradelink/pull/70)의 주문 참조, [#71](https://github.com/kisbi3/ktradelink/pull/71)의 구독 태그 | 자료의 실제 출처와 주문 식별, 서버 이벤트 순번·누락 복구는 미확인이다. |
| [#2](https://github.com/kisbi3/ktradelink/issues/2) · [#5](https://github.com/kisbi3/ktradelink/issues/5) | [종목 목록 교체 규칙](../brokers/symbol-master-evidence-2026-11-05.md#local-refresh-policy-for-kis-and-kiwoom)과 [7개사 비교표](seven-broker-offline.ko.md) | 원천 자료의 갱신 주기·완전성, 신한의 최신 명세·테스트 권한, 시세 이용 조건은 별도 확인이 필요하다. |

## 기준점에서 확인한 범위

| 영역 | 확인 결과 | 적용 범위 |
| --- | --- | --- |
| 세션과 인증 | [엔진 종료](https://github.com/kisbi3/ktradelink/pull/73)와 [개별 클라이언트 종료](https://github.com/kisbi3/ktradelink/pull/74) 중 새 요청 차단, 늦은 토큰 저장 거절, 정리 재시도를 검증했다. | 로컬 정리로 이미 허용한 전송을 취소하거나 서버 토큰을 폐기할 수 없다. |
| 공개 API | 동기·비동기 엔진의 공통 메서드 8개에서 매개변수와 반환형 선언이 일치했다. | 실행 중 발생하는 예외, 취소, 전송 상태는 별도로 대조한다. |
| 성능 | [6개사 합성 현재가 측정](../usage/benchmarks.md#ticker-argument-conversion-on-windows)에서 PyO3 직접 호출의 p50은 18.0~23.5%, Python 래퍼의 p50은 16.1~20.8% 감소했다. | Windows에서 가격 필드가 하나인 입력으로 8쌍을 비교했다. 통신 지연과 대량 호가 처리 비용은 포함하지 않았다. |
| 통합 검증 | [Python](https://github.com/kisbi3/ktradelink/actions/runs/50508466719), [Rust Core](https://github.com/kisbi3/ktradelink/actions/runs/50508466686), [6개사 디코더](https://github.com/kisbi3/ktradelink/actions/runs/50508466767) 워크플로가 병합 후 통과했다. | 실행한 작업 10개가 성공했고 PR 전용 작업 1개는 제외됐다. 실제 인증과 시세 수신은 미검증 상태다. |

## P0 · 재현된 문제와 기본 계약

| 작업 | 현재 근거 | 완료 기준 |
| --- | --- | --- |
| [네이티브 버전 오류 처리 #14](https://github.com/kisbi3/ktradelink/issues/14) | 가짜 모듈에서 [`core_version()`](../../src/ktradelink/_native.py)의 `CORE_VERSION`이 없으면 `AttributeError`가 발생하고 빈 문자열은 그대로 반환된다. | 누락·빈 문자열·문자열이 아닌 값은 모두 `NativeCoreUnavailable`로 처리한다. 정상 버전은 그대로 반환하고 하위 의존성의 import 오류는 보존한다. |
| [값 모델 명세 동기화 #9](https://github.com/kisbi3/ktradelink/issues/9) | [명세](../specifications/normalized-models-v0.1.json)에 미구현 표시가 남아 있고 [`OrderBookLevel`](../../src/ktradelink/models/order_book.py)이 빠졌다. | `Ticker`, `Candle`, `OrderBook`, `OrderBookLevel`의 구현 상태와 필수·선택 필드를 실제 클래스와 대조한다. 호가 단계의 `price`와 `quantity`는 모두 필수이며 수량 0을 보존한다. 증권사별 검증 상태는 별도로 표기한다. |
| [Rust와 Python의 문자열 검증 #14](https://github.com/kisbi3/ktradelink/issues/14) | [Rust의 출처 설명 검사](../../crates/ktradelink-core/src/lib.rs)와 [Python의 표시 가능 문자 검사](../../src/ktradelink/models/_validation.py)의 허용 범위가 다르다. | `scope_description`의 허용 규칙을 정하고 두 구현에서 U+200B, U+2028, U+2029, 앞뒤 공백과 정상 문구를 대조한다. `BROKER_COMPOSITE`의 출처 설명은 계속 필수로 둔다. |
| [민감정보 노출 방지 #3](https://github.com/kisbi3/ktradelink/issues/3) | 오류와 메타데이터에 대한 기존 검사를 확장할 수 있다. | 합성 식별 문자열을 넣고 성공·실패·취소 경로의 예외 체인, 로그, 객체 표시와 진단 출력에 남지 않는지 자동 검사한다. |

## P1 · 설치, API 일관성, 부하 검증

| 작업 | 오프라인 검증 방법과 완료 기준 |
| --- | --- |
| [패키지 설치 #14](https://github.com/kisbi3/ktradelink/issues/14) | 저장소 밖의 깨끗한 환경에서 소스 배포본(sdist)만으로 네이티브 휠을 다시 빌드한다. 의존성 메타데이터와 `pip check` 결과를 확인하고 Python 단독 설치도 유지한다. |
| [CI 재현성 #3](https://github.com/kisbi3/ktradelink/issues/3) | 개발 의존성의 버전 정책과 GitHub Actions의 고정 커밋·갱신 절차를 정한다. 공개 타입 검사와 PyO3 바인딩의 Clippy 검사 범위를 명시한다. |
| [공개 API와 모듈 책임 #58](https://github.com/kisbi3/ktradelink/issues/58) | 같은 합성 응답을 동기·비동기 엔진에 넣어 반환값, 예외 유형, `stage`, `delivery`를 대조한다. 취소처럼 의도된 차이를 기록하고, 중복이 확인된 요청 검증·오류 변환부터 공통화한다. |
| [전송 장애와 동시성 #17](https://github.com/kisbi3/ktradelink/issues/17) | 모의 전송에서 지연, 본문 잘림, 연결 종료, 인증 거부, 취소와 종료가 겹치는 순서를 재현한다. 전송 횟수와 결과 분류를 확인하고 토큰·작업·잠금이 남는지 검사한다. |
| [고부하 성능 #12](https://github.com/kisbi3/ktradelink/issues/12) | 호가 깊이, 메시지 크기, 연속 이벤트 수를 바꿔 처리량, p50·p95, 메모리 할당과 GIL 경합을 반복 측정한다. 디코딩, Python 객체 생성과 모의 전송 시간을 분리해 보고한다. |

## P2 · 기능 확장 준비와 문서

| 작업 | 오프라인에서 만들 수 있는 결과물 |
| --- | --- |
| [종목 목록 #2](https://github.com/kisbi3/ktradelink/issues/2) | [한국투자·키움 종목 원천 자료](../brokers/symbol-master-evidence-2026-11-05.md)를 기준으로 갱신·무효화 정책과 불완전한 응답이 정상 캐시를 덮어쓰지 않는 테스트를 작성한다. |
| [실시간 상태 #58](https://github.com/kisbi3/ktradelink/issues/58) | [구독 상태 모델](../usage/streaming.ko.md)에 중복·누락·역순 이벤트와 재연결 후 이전 구독의 이벤트를 재생해 처리 규칙을 검증한다. |
| [계좌·주문 인터페이스 #58](https://github.com/kisbi3/ktradelink/issues/58) | [합성 계좌 페이지와 외부 보고 상태](../decisions/0029-offline-account-and-order-interfaces.md)로 정정·취소·부분 체결의 경계 사례를 늘린다. 체결을 추정하거나 주문을 실행하지 않는다. |
| [7개사 비교 #5](https://github.com/kisbi3/ktradelink/issues/5) | [비교 범위](initial-broker-scope.md)에 따라 신한 i indi의 실행 환경, 접근 조건과 자료 공백을 정리한다. 신한은 6개사 디코더 검증 대상과 구분한다. |
| [설치·사용 안내와 이슈 정리 #56](https://github.com/kisbi3/ktradelink/issues/56) | 키 없이 실행하는 예제와 예상 결과를 확인한다. 병합으로 충족된 항목에는 해당 PR을 연결하고, 추가 근거가 필요한 항목은 열린 이슈에 남긴다. |

## 추가 근거가 필요한 항목

아래 항목은 공식 문서나 사용이 허용된 비식별 예시로 먼저 확인한다.
출처와 버전 또는 확인일을 남기고, 해석이 확정될 때까지 현재의 제한을 유지한다.

| 증권사 | 확인할 내용 |
| --- | --- |
| 한국투자 | [토큰 절대 만료 시각의 시간대와 재발급 시 상대 수명과의 관계](../brokers/prepaper-wire-2026-12-19.md), 응답 거래소 |
| 키움 | [첫 별도 승인 모의 조회에서 `ka10001`·`ka10004` 가격의 절댓값과 증권사 화면 대조](../brokers/prepaper-wire-2026-12-19.md), 빈 호가 단계의 의미, [WebSocket 경로의 문서 간 차이](../usage/streaming.ko.md) |
| LS | [모의투자 REST 경로와 사용 권한](../brokers/paper-environment-evidence-2026-11-05.md), 거래소별 응답 출처 |
| DB | [인증 요청 방식, 동일 토큰을 다시 받았을 때 남은 수명과 계좌 환경 구분](../decisions/0015-db-toss-candidate-wire.md) |
| 토스 | [다른 프로세스가 토큰을 교체했을 때의 동작](../decisions/0015-db-toss-candidate-wire.md), 시세 출처와 시각 |
| 메리츠 | [단말 등록 요건과 종목·시장별 응답 및 권한](../brokers/meritz-ticker-2026-12-19.md) |

## 키 없이 확인하는 방법

[설치 및 사전 점검 안내](../usage/prepaper.ko.md)에 따라 네이티브 확장을
준비한 뒤 저장소 루트에서 실행한다. 아래 명령은 증권사에 요청을 보내지 않는다.

```sh
python tools/check_connection.py --json
python tools/paper_smoke.py --broker kis
python tools/paper_smoke.py --broker kis --book
python tools/paper_smoke.py --broker kiwoom
python tools/paper_smoke.py --broker kiwoom --book
```

`check_connection.py --json`은 구성별로 JSON 한 줄씩 출력한다.
`environment`가 `live`인 줄도 `mode`는 `offline`이다.
기준 커밋에서 기대하는 결과는 다음과 같다.

- **통과 8건** — 6개사의 실전용 구성과 한국투자·키움의 모의투자용 구성에서 `status`가 `pass`다.
- **차단 4건** — LS·DB·토스·메리츠의 모의투자용 구성은 `blocked`다. 실전 주소로 대체하지 않는다.
- **전송 없음** — 한국투자·키움의 현재가와 호가 점검 4건은 각각 `route=ok decoder=ok sent=no`를 출력한다.

각 변경은 [독립 검토와 병합 절차](../../AGENTS.md)에 따라 고정 커밋에서
검증한다. 실제 인증, 시세 수신, 계좌 접근, 주문과 스트리밍은 이 계획의
범위 밖이며 각각 별도 승인이 필요하다.
