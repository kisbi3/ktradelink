# 실시간 시세 구독 상태 점검

> 실제 시세를 받으려면 [`broker.stream()`](guide.ko.md#19-실시간-체결과-호가)을 쓰세요. 이 문서는 연결 없이 구독 순서만 연습하는 별도 도구를 설명합니다.

`ktradelink.streaming.SubscriptionState`는 구독할 종목과 확인된 구독을
분리해 관리합니다. 한 실행 흐름에서 연결 준비, 변경 확인, 끊김을 순서대로
기록합니다. 네트워크 연결이나 인증, 패킷 생성, 시세 수신 기능은 없습니다.
계좌·주문·잔고 채널은 받지 않습니다.

`kis`, `kiwoom`, `ls`, `db`, `toss`, `meritz`와 `paper` 또는 `live`는
어느 환경을 대상으로 점검하는지 구분하는 표지입니다. 해당 조합을 입력해도
증권사 지원 여부나 접속 권한이 확인되지는 않습니다. 아무 환경으로도 자동
전환하지 않습니다. 실제 연결 가능 여부는 별도로 검증해야 합니다.

## 구독 변경과 재연결을 로컬에서 확인하기

아래 예시는 임의의 시간과 확인 결과를 사용합니다. 키와 네이티브 모듈이
필요 없습니다.

```python
from ktradelink.streaming import SubscriptionState, Topic

state = SubscriptionState(
    "kiwoom", environment="paper", capacity=2, backoff_ms=(10_000, 30_000),
)
trade = Topic("005930", "KRX", "trades")
book = Topic("005930", "KRX", "order_book")
state.subscribe(trade)
first = state.begin(now_ms=0)
state.ready(first)
request = state.propose(first)
assert request is not None and request.added == (trade,)
state.acknowledge(request, accepted=True)
assert state.is_current(request, trade)

queued = state.tag_event(request, trade)
assert queued is not None and state.is_current_event(queued)
state.unsubscribe(trade)
state.subscribe(trade)
assert state.propose(first) is None
assert state.is_current(request, trade)
assert not state.is_current_event(queued)
fresh = state.tag_event(request, trade)
assert fresh is not None and state.is_current_event(fresh)

state.subscribe(book)
pending = state.propose(first)
gap = state.disconnect(first, now_ms=500)
assert gap.pending is pending and gap.previously_active == (trade,)
assert gap.retry_at_ms == 10_500 and not state.is_current(request, trade)
assert not state.is_current_event(fresh)

state.unsubscribe(trade)
second = state.begin(now_ms=10_500)
state.ready(second)
change = state.propose(second)
assert change is not None and change.added == (book,)
state.acknowledge(change, accepted=True)
assert state.active == (book,)
state.close()
```

## 큐에서 오래된 이벤트 거르기

`is_current(change, topic)`은 지금 유효한 구독인지 검사합니다. 예제처럼
변경을 제안하기 전에 취소했다가 다시 선택하면 구독 목록에 차이가 없어
이전 `change`가 여전히 유효합니다. 이때 취소 전에 쌓인 이벤트와 다시
선택한 뒤 들어온 이벤트를 구분하려면 다음 두 단계를 사용하세요.

1. 큐에 넣을 때 `tag_event(change, topic)`을 호출합니다. 반환값이
   `None`이면 이벤트를 버립니다. 그 외에는 반환된 `StreamEventTag`
   객체를 이벤트와 함께 보관합니다.
2. 꺼낼 때 보관한 객체로 `is_current_event(tag)`를 호출합니다.
   `False`이면 이벤트를 버립니다. 이 시점에 새 태그를 발급받으면
   대기 중 일어난 구독 취소를 알아낼 수 없습니다.

구독을 취소하면 해당 종목·시장·채널의 태그가 즉시 만료됩니다. 변경을
거절한 뒤 다시 선택해도 만료된 태그가 되살아나지 않습니다. 다른 항목의
태그는 유지되며, 전체 변경이 승인되거나 연결이 끊기거나 종료되면
기존 태그가 모두 만료됩니다. 같은 항목의 연속된 이벤트는 태그 하나를
공유합니다. 복사한 태그나 다른 상태 객체가 발급한 태그는 거절합니다.

이 검사는 한 실행 흐름의 로컬 큐에만 적용됩니다. 큐에 넣기 전에
지연된 데이터의 원래 시점이나 서버의 누락·중복은 판별할 수 없습니다.

## 상태를 해석하는 방법

- `Topic`은 공통 형식의 종목 코드, 시장, 채널로 구분합니다. 같은 종목도
  `KRX`, `NXT`, `BROKER_COMPOSITE`는 각각 다른 항목입니다. 채널은
  시장 체결 시세 `trades`와 호가 `order_book`만 선택할 수 있습니다.
  증권사별 종목·시장·채널 조합이나 전용 코드 변환은 검증하지 않습니다.
- `desired`는 사용자가 지금 원하는 목록입니다. `active`는 현재 연결에서
  마지막으로 확인한 목록입니다. `pending`은 확인을 기다리는 변경입니다.
  `subscribe`와 `unsubscribe`는 중복 호출해도 의도만 갱신합니다.
- `ready`는 외부에서 연결 준비를 확인한 경우에 기록합니다. `propose`는
  변경을 하나씩 확정하고 차이가 없으면 `None`을 반환합니다. 반환한
  `desired`는 전체 목표 목록이고 `added`와 `removed`는 직전 확인 목록과의
  차이입니다. 변경 대기 중 구독 의도를 수정해도 이전 요청의 내용은 유지됩니다.
- `accepted=True`는 변경 전체가 확인된 경우에만 사용합니다. 기존 상태가
  그대로 유지된 거절에는 `False`를 사용합니다. 일부만 적용됐거나 응답이
  불명확하면 `disconnect`로 현재 연결을 무효화합니다. 이 함수는 실제
  소켓을 닫거나 증권사의 세션을 초기화하지 않습니다.
- 확인 응답에는 발급받은 변경 객체 자체를 전달합니다. 다른 연결의 응답,
  복사본이나 중복 응답을 거절합니다.
- `disconnect`는 연속성 단절을 `StreamGap`으로 알립니다. 재연결 후 처음부터
  최신 희망 목록의 확인을 다시 받아야 합니다. 누락 데이터를 보간하거나
  REST 응답으로 대체하지 않습니다. `close`는 희망 목록까지 지우고 종료합니다.
- `capacity`는 희망 목록의 로컬 상한입니다. `now_ms`에는 한 단조 시계의
  밀리초 값을 전달합니다. `backoff_ms`는 인스턴스 전체에 적용되는 유한한
  재연결 대기 시간 목록입니다. 기본값인 빈 튜플은 재연결을 허용하지 않습니다.
  `retry_at_ms`가 `None`이면 재연결 횟수를 모두 사용했습니다. 자동 재접속이나
  예약 작업은 없습니다. 예시 수치는 증권사의 요청 제한을 나타내지 않습니다.

## 합성 큐에서 중복·누락·역순 재생하기

내부 검증용 `ReplayCursor`는 한 구독 태그에서 1부터 시작하는 합성 순번만
검사합니다. 같은 태그의 순번을 `1, 1, 3, 4, 2, 1, 3` 순서로 넣으면
`current, duplicate, gap, gap, current, earlier, current`를 반환합니다.
다음 순번만 받아들이므로 2가 도착하기 전에 본 3과 4는 처리하지 않습니다.
빠진 순번 이후의 자료는 호출자가 명시적으로 다시 넣어야 합니다.
다른 종목·채널, 구독 해제 전 또는 재연결 전 태그는 `stale`로 거절합니다.
이 규칙은 로컬 큐 테스트에만 쓰입니다. 증권사 메시지의 순번 형식이나
누락 복구 가능성은 확인되지 않았습니다.

## 실제 연결 전 확인 과제

[6개사 공식 자료 검토 기록](../brokers/websocket-evidence-2026-11-05.md)의
10절에 따라 전송 보안, 환경, 인증, 구독 확인, 시세 유실, 재연결 한도와
시장 식별을 증권사별로 검증해야 합니다. 이 모듈에는 증권사 주소나 패킷
상수, 인증 정보가 없고 기존 REST 기능 목록에도 영향을 주지 않습니다.

2026-12-19 KST에 공개 자료를 재확인했습니다. 키움의
[주식체결 0B 안내](https://openapi.kiwoom.com/guide/apiGuideContents/14/0B)는
`/api/websocket`을 표시합니다. 문서 버전은 확인되지 않았습니다. 공식 SDK
`9234fda16a6631588e210a608cabf66186dc40ef`의
[같은 0B 예제](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/실시간시세/subscribe_domestic_stock_trade_async.py)는
`/api/dostk/websocket`을 사용합니다.
[구독 패킷 예제](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/realtime/packets.py)도
변경 시 기존 목록을 유지하거나 교체하는 옵션을 구분합니다. 2026-12-23에
`/api/dostk/websocket`으로 [모의 서버 연결을 확인](../brokers/real-time-quotes-2026-12-23.md)했고, 다른 주소는 써 보지 않았습니다.
`SubscriptionChange` 하나가 증권사 패킷 하나와 대응한다고 가정하지 않습니다.
