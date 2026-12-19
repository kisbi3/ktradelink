# 계좌 응답의 오프라인 변환

2026-12-19 KST에 확인한 공개 자료와 합성 입력을 사용한 #58의 실험적
인터페이스입니다. 실제 계좌에 접속하거나 요청을 생성하지 않습니다.
`BrokerEngine`의 네트워크 기능 목록은 그대로 유지합니다.

## 사용 예

```python
from decimal import Decimal
from ktradelink.accounts import AccountSource, decode_account_page

source = AccountSource("kiwoom", "paper", "kt00001", "2")
page = decode_account_page(source, {
    "return_code": 0,
    "entr": "0001000.00",
    "ord_alow_amt": "0",
})
assert page.deposit == Decimal("1000.00")
assert page.orderable_amount == Decimal("0")
assert page.holdings is None

source = AccountSource("kis", "paper", "VTTC8434R", "02")
page = decode_account_page(source, {
    "rt_cd": "0",
    "output1": [{"pdno": "005930", "hldg_qty": "0"}],
    "output2": [{"dnca_tot_amt": "50"}],
})
assert page.holdings[0].quantity == 0
assert page.holdings[0].available_quantity is None
```

한 번에 한 페이지를 변환합니다. `holdings=None`이면 보유 종목을 다루지
않는 조회입니다. `holdings=()`이면 해당 페이지에 행이 없습니다. 다음
페이지 존재 여부와 전체 잔고는 판단하지 않습니다. 동일 종목의 여러 행과
보유 수량이 0인 행도 순서대로 유지합니다. `broker_symbol`은 응답의 원문
식별자입니다. [ADR 0016](../decisions/0016-krx-symbol-grammar.md)에 따라
문자를 임의로 떼거나 붙여 시세 요청 종목으로 바꾸지 않습니다.

## 지원 범위와 출처

| 증권사 | 합성 입력 계약 | 검증 범위 |
| --- | --- | --- |
| 한국투자 | 잔고, 매수 가능 금액 | 아래 두 TR의 환경별 코드와 허용 필드만 변환 |
| 키움 REST | 보유 종목, 예수금 상세 | 조회 유형과 시장을 구분해 두 TR의 필드만 변환 |
| LS | 차단 | 잔고 TR의 응답과 모의 REST 환경 선택 검증 필요 |
| DB | 차단 | 결제기준과 체결기준 잔고가 별도 필드이며 공용 서버의 키 선택 검증 필요 |
| 토스 | 차단 | 모의 서버와 계좌별 조회 범위 검증 필요 |
| 메리츠 | 차단 | 모의투자 제외, 실전 계좌 응답도 미검증 |

나머지 4개사의 실전·모의 입력을 모두 거절합니다. [6개사 계좌 TR 조사표
9번](capability-inventory-2026-11-05.md)과 [모의 시세 환경 근거](paper-readiness-2026-12-19.md)는
후속 검토 자료입니다. DB의 [공식 예제](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/examples/kr_stock_order/kr_stock_inquire_balance.py)
역시 `BalQty`와 `BalQty0`을 구분합니다. 이번에는 어느 쪽도 공통 수량으로
지정하지 않았습니다.

### 한국투자증권

공식 SDK `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0` 기준입니다.
[상태 처리](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py)에
따라 문자열 `rt_cd="0"`을 요구합니다.

- [잔고 예제](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_balance/inquire_balance.py)와
  [필드표](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_balance/chk_inquire_balance.py)를
  대조했습니다. 실전 `TTTC8434R`, 모의 `VTTC8434R`입니다. `query_type`에
  `INQR_DVSN`의 대출일별 `01` 또는 종목별 `02`를 지정합니다. `output1`의
  `pdno`, `hldg_qty`, `ord_psbl_qty`를 각각 종목, 보유 수량, 주문 가능
  수량으로 읽습니다. `output2` 한 행의 `dnca_tot_amt`만 예수금으로 받습니다.
- [매수 가능 조회](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_psbl_order/inquire_psbl_order.py)와
  [필드표](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_psbl_order/chk_inquire_psbl_order.py)에
  따라 실전 `TTTC8908R`, 모의 `VTTC8908R`를 구분합니다. `query_type="01"`
  (시장가 `ORD_DVSN`)과 `requested_symbol`을 요구합니다. `output`의
  `ord_psbl_cash`는 `orderable_cash`, `nrcvb_buy_amt`는 미수 없는 매수
  금액 `non_receivable_buy_amount`입니다. 최대 매수금액이나 예수금으로
  누락 필드를 대체하지 않습니다. CMA·해외 포함 여부 등 모든 요청 조건을
  재현할 수 없으므로 이 값으로 주문 가능 여부를 결정하지 않습니다.

### 키움 REST

공식 SDK `9234fda16a6631588e210a608cabf66186dc40ef` 기준입니다.
예제에서 허용한 상태 누락은 거절하고 정수 `return_code=0`을 요구합니다.

- [계좌평가잔고내역 예제](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/계좌/get_domestic_account_evaluation_balance.py)와
  [kt00018 가이드](https://openapi.kiwoom.com/m/guide/apiguide/08/kt00018)
  (버전 표시 없음)를 확인했습니다. `query_type`은 합산 `1` 또는 개별 `2`이며
  이 변환기는 `requested_venue="KRX"`만 허용합니다. `acnt_evlt_remn_indv_tot`
  안의 `stk_cd`, `rmnd_qty`, `trde_able_qty`를 각각 종목, 보유 수량,
  매매 가능 수량으로 읽습니다. 주식 접두어 `A`와 숫자 6자리만 허용하고
  ELW·ETN 등 다른 형식의 행이 섞이면 페이지 전체를 거절합니다.
- [예수금 상세 예제](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/계좌/get_domestic_deposit_detail.py)
  `kt00001`은 일반 조회 `2`와 추정 조회 `3`을 구분합니다. 최상위
  `entr`와 `ord_alow_amt`를 각각 `deposit`, `orderable_amount`로
  옮깁니다. D+2 추정 예수금, 증거금률별 금액을 대신 사용하지 않습니다.

## 한계와 재현

`AccountSource`는 호출자가 지정하는 합성 입력의 맥락입니다. 응답만으로
계좌·환경·시장·통화를 인증할 수 없습니다. 실제 전송 단계의 인증, 요청과
응답의 연결, 헤더 확인, 연속 조회, 단위 검증은 별도 과제입니다.
입력에는 비식별 합성 데이터로 만든 일반 Python `dict`만 사용하세요.
중복 JSON 키 검출이나 원문 파싱은 범위에 포함하지 않습니다.

금액은 제한된 십진 문자열에서 `Decimal`로 그대로 옮기며 수량은 음수가
아닌 정수 문자열만 받습니다. 숫자 길이 제한과 허용 형식은 이 변환기의
정책입니다. 알 수 없는 필드는 보관하지 않고 잘못된 값은 정적 오류로
거절합니다. 반환 객체에는 원문 본문, 계좌 식별자, 메시지, 연속 키,
인증 정보를 담지 않습니다.

### 조회별 합성 입력 검사

`decode_account_page`와 `AccountPage`는 입력 시점에 `AccountSource`의
증권사, 환경, TR, 조회 조건을 다시 확인합니다. 직접 넘긴 보유 행도
해당 증권사의 종목 표기와 수량 형식을 충족해야 합니다.

성공 상태를 확인한 뒤 최상위 객체와 변환 대상인 보유 행, 잔고 요약,
매수 가능 금액 객체를 각각 검사합니다. 이 변환기가 읽는 다른 조회의
필드나 위치가 잘못된 필드가 섞이면 `ResponseSchemaError`로 페이지
전체를 거절합니다. 예를 들어 한국투자 잔고의 `output1`, `output2`와
매수 가능 조회의 `output`을 합치거나 키움의 `acnt_evlt_remn_indv_tot`와
`entr`를 최상위에 함께 넣을 수 없습니다. 다른 조회의 필드가 빈 목록,
`None`, `"0"`이어도 같습니다. 증권사가 요청을 거절한 상태라면
기존대로 `BrokerRejected` 예외가 먼저 발생합니다.

이 검사는 합성 입력을 구분하기 위한 SDK 정책입니다. 변환 대상이 아닌
부가 필드 내부까지 탐색하지 않습니다. 같은 형식의 두 요청이 섞였는지
또는 실제 응답이 어느 요청에 속하는지는 이 검사로 확인할 수 없습니다.

```bash
python -m pytest -q tests/test_accounts.py
```
