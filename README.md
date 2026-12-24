# KTradeLink

**한국 증권사 Open API를 같은 Python 코드로 씁니다.**

증권사마다 다른 요청 방식, 필드 이름, 오류 코드를 하나의 사용법으로 맞추는 오픈 소스 라이브러리입니다.
[CCXT](https://github.com/ccxt/ccxt)의 통합 API 방식을 참고했습니다.

> **시험 단계(pre-alpha)입니다.** 사용법이 바뀔 수 있고, 실제 서버에서 확인한 범위가 아직 좁습니다.
> 실전 주문은 메리츠의 [미국 주식 1주 주문과 취소](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/meritz-orders-2026-12-24.md)만 실제 계좌에서 확인했습니다. 투자 결과의 책임은 사용자에게 있습니다.

```python
import ktradelink as kt

with kt.open_broker("kiwoom", "paper", account="1234") as broker:  # 모의 계좌번호 끝자리
    print(broker.fetch_ticker("005930").last)
```

증권사를 바꿔도 `fetch_ticker`를 쓰는 코드는 그대로입니다. `open_broker`는 키를 내 컴퓨터의 폴더에서 읽어 그 증권사에만 보냅니다.

**[한국어 사용 가이드](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md)** · [모든 문서](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/README.md) · [질문과 버그 신고](https://github.com/kisbi3/ktradelink/issues)

## 지원 범위

| 증권사 | 구현한 기능 | 실제 서버 확인 |
| --- | --- | --- |
| 키움 | 현재가, 호가, 일봉, 분봉, 틱봉, 체결 목록, 종목 목록, 잔고, 주문 | [조회 일부](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/kiwoom-paper-reads-2026-12-22.md) (모의, 실전)와 [모의 주문](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/kiwoom-paper-reads-2026-12-22.md#krx-orders-2026-12-23) (1주). 실전 주문은 아직 |
| 메리츠 | 현재가, 호가, 일봉, 분봉, 체결 목록, 잔고, 미체결·체결 조회, 지정가 주문 | [조회 일부](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/meritz-reads-2026-12-22.md) (실전). 국내 주문은 아직 |
| 한국투자 | 현재가, 호가 | 아직 |
| DB | 현재가, 호가 | 아직 |
| 토스 | 현재가, 통합 호가, 종목 목록 | 아직 |
| LS | 현재가 | 아직 |

표는 국내 주식 기준입니다. **미국 주식**은 6개사의 [현재가, 호가, 일봉](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#18-미국-주식-시세)과 키움, 메리츠의 [분봉, 체결 목록](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#미국-분봉)을 구현했습니다. [키움 모의 서버](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/kiwoom-us-reads-2026-12-22.md)와 [메리츠 실전 서버](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/meritz-us-reads-2026-12-22.md)에서 일부 종목을 확인했고, 한국투자, LS, DB, 토스는 아직 실제 서버에서 확인하지 않았습니다. 미국 주식의 [주문과 잔고](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#미국-모의-주문과-잔고)는 키움 모의투자용을 구현했고, 모의 서버에서 한 종목 1주로 매수, 정정, 취소, 매도를 확인했습니다. 메리츠는 [달러 잔고와 보유 종목](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#메리츠-미국-잔고)을 읽고, [주문](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#메리츠-실전-주문)은 실제 계좌에서 [1주 지정가 주문 두 건과 취소](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/meritz-orders-2026-12-24.md)만 확인했습니다.

키움과 메리츠의 [실시간 체결과 호가](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#19-실시간-체결과-호가)도 받습니다(국내, 미국). 국내 시세는 KRX, NXT, 통합 중에서 고를 수 있고, 메리츠에는 NXT와 통합의 실시간 호가가 없습니다. 실제 서버에서 연결을 일부러 끊었을 때 자동으로 다시 연결됐지만, 몇 시간씩 켜 두는 시험은 아직 하지 않았습니다. "아직"인 기능은 공식 자료와 가짜 응답으로만 시험했습니다.

### 목표

위 6개 증권사에서 **시세, 잔고, 주문을 같은 코드로** 쓰는 것이 목표입니다. 날짜를 약속하는 일정은 아닙니다.

1. 키움의 실전 주문을 실제 서버에서 확인합니다. 모의 주문은 1주로 확인했습니다.
2. 한국투자, LS, DB, 토스의 시세를 실제 서버에서 확인하고, 공식 문서가 있는 범위에서 일봉, 잔고, 주문을 넓힙니다.
3. 키움 모의투자에서 확인한 미국 주식 주문과 잔고의 범위를 넓힙니다.
4. 실시간 시세의 범위를 넓힙니다. 지금은 키움과 메리츠의 체결과 10단계 호가입니다.

증권사가 제공하지 않는 기능은 비슷하게 흉내 내지 않고 "지원 안 함"으로 알립니다.

## 설치

```bash
python -m pip install ktradelink
```

일반 Python(CPython) 3.11 이상에서 됩니다. Windows x86-64, macOS(Intel, Apple), Linux x86-64와 ARM64(glibc 2.17 이상)를 지원하고 Rust는 필요 없습니다.
그 밖의 환경이나 개발용으로는 [소스에서 설치](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#소스에서-설치)하세요. 바뀐 점은 [변경 기록](https://github.com/kisbi3/ktradelink/blob/main/CHANGELOG.md)에 있습니다.

키 없이 먼저 써 보려면 [시뮬레이터](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/simulator.md)를 쓰세요. 외부로 아무것도 보내지 않습니다.

## 안전장치

- 모의투자(`"paper"`)와 실전(`"live"`)은 꼭 직접 적어야 합니다. 서로 대신 쓰지 않습니다.
- 잔고 조회와 주문은 각각 따로 허용해야 하고, 실전 주문은 하나를 더 허용해야 합니다.
- 주문은 최대 한 번만 보내고 자동으로 다시 보내지 않습니다. 결과가 불확실하면 `OrderOutcomeUnknown`으로 알립니다.
- 키, 토큰, 계좌번호는 오류 메시지에 나오지 않습니다.
- 주문 한 건의 수량과 금액은 [한도](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/guide.ko.md#주문-한도)를 정하면 막아 줍니다. **정하지 않으면 한도가 없고, 주문 횟수와 손실은 막아 주지 않습니다.** 내 코드에서 직접 제한하세요.

## 주의

이 프로젝트는 개인이 만드는 비공식 라이브러리이며, 어떤 증권사와도 제휴하지 않았습니다. 투자 권유나 조언이 아닙니다.
소프트웨어 오류, 시세 지연, 잘못된 주문으로 손실이 생길 수 있으니 모의투자에서 충분히 시험하세요.
증권사 API 약관과 시세 재배포 조건은 사용자가 확인하고 지켜야 합니다.

**앱 키, 토큰, 계좌번호를 이슈나 PR에 올리지 마세요.** 보안 문제는 [신고 방법](https://github.com/kisbi3/ktradelink/blob/main/SECURITY.md)을 따라 주세요.

## 참여하기

[기여 안내](https://github.com/kisbi3/ktradelink/blob/main/CONTRIBUTING.md)와 [설계와 현재 상태](https://github.com/kisbi3/ktradelink/blob/main/docs/architecture/README.md)를 먼저 읽어 주세요.
코드는 AI 도구(Claude Code, ChatGPT)가 작성하고 서로 검토하며, 관리자가 병합을 승인합니다.

## English

KTradeLink is an unofficial, pre-alpha Python library that gives Korean securities brokers' Open APIs one
interface. It covers Korean equities and US stocks: quotes, bars, trade lists, real-time trades and books, account reads and orders, depending on the broker. Install it with `pip install ktradelink`. Kiwoom and Meritz reads have been checked on real servers in a small
number of cases. One-share orders have been checked on Kiwoom's paper server, and [two US orders](https://github.com/kisbi3/ktradelink/blob/main/docs/brokers/meritz-orders-2026-12-24.md) for one share on a live Meritz account. Everything else, including live orders at Kiwoom, is tested with synthetic data only. The main guide is in Korean. See the
[usage hub](https://github.com/kisbi3/ktradelink/blob/main/docs/usage/README.md) and the [design and status page](https://github.com/kisbi3/ktradelink/blob/main/docs/architecture/README.md).
Not investment advice. Use it at your own risk.

[MIT License](https://github.com/kisbi3/ktradelink/blob/main/LICENSE)
