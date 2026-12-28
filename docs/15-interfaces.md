# 15 · 모듈 간 공통 계약

[계좌 정책](07-api.md) · [위험 정책](02-policy.md) · [저장 구조](16-database.md)

## CORE-001 계좌와 잔고

| 계약 | 필수 요소 | 검증 규칙 |
|---|---|---|
| AccountScope | environment, broker_id, account_id | 환경은 live, paper, simulation 중 하나. 앞에서부터 실전·증권사 모의·내부 가상을 뜻한다. 빈 값과 모르는 환경은 거부한다. 내부 가상은 전용 가상 연결 ID만 사용한다 |
| BalanceSnapshot | scope, status, observed_at, balance_krw, error_code | status는 ok, partial, unavailable. 시각은 시간대가 있는 수집 시각. 금액은 원 단위 정수 또는 미확인. 오류 사유는 안전한 분류 코드다 |
| BalanceSummary | expected_scopes, snapshots, complete, total_krw, reasons | 동일 환경에서 요청 범위와 응답을 대조한다. 유효한 전체 조회만 합계를 확정한다. 중복·범위 불일치·빈 요청은 거부하고 누락·부분 조회·실패 시 합계는 미확인으로 둔다 |
| 실행 기본값 | orders_enabled | 기본값은 false다. 이 단계에는 활성화 경로나 주문 전송 코드가 없다 |

- ok는 금액 필수, 오류 없음이다. 0원도 정상이다. partial과 unavailable은 현재 확정 금액을 비우고 사유를 남긴다. 이전 성공값은 기준 시각과 함께 별도 표시하며 합산하지 않는다.
- 계좌 ID는 내부 가상 식별자다. 별칭이나 실제 계좌번호를 식별 키로 쓰지 않는다. 시간 비교는 같은 기준으로 변환하고 표시는 한국시간을 쓴다. 실수 금액과 참·거짓을 정수 금액으로 받아들이지 않는다.
- 가상 사례에서 paper의 demo-a 계좌 A가 0원, demo-b 계좌 A가 300원이면 합계는 300원이다. 후자 응답이 없으면 합계 미확인이다. demo-b의 live 응답으로 보완하지 않는다.

### Python에서 사용하는 방법

`backend.contracts`의 공개 계약을 사용한다. 아래는 [T01 통합 시험](../tests/unit/contracts/test_contract_flow.py)과 같은 가상 예시다.

```python
from datetime import datetime, timezone
from backend.contracts import AccountScope, BalanceSnapshot, BalanceSummary, orders_enabled

a = AccountScope("paper", "demo-a", "A")
b = AccountScope("paper", "demo-b", "A")
at = datetime(2026, 12, 28, tzinfo=timezone.utc)
zero = BalanceSnapshot(a, "ok", at, 0)
other = BalanceSnapshot(b, "ok", at, 300)
assert BalanceSummary([a, b], [other, zero]).total_krw == 300

result = BalanceSummary([a, b], [zero])
assert not result.complete and result.total_krw is None
assert result.reasons == ((b, "missing"),)
assert orders_enabled is False
```

호출자는 한 번의 조회에 속한 요청과 응답을 리스트나 튜플로 전달한다. 집계는 과거 조회를 저장하거나 시각만으로 응답의 최신성을 판정하지 않는다. 요청과 응답은 튜플로 보관하며 `complete`, `total_krw`, `reasons`는 입력에서 계산한다. 사유는 요청 순서대로 미확인 계좌와 분류 코드를 짝지어 반환한다.

다음은 CORE-001의 입력 검증을 위한 구현 선택이다. 실제 증권사별 원문 변환과 계좌 권한은 후속 작업에서 검증한다.

- 내부 식별자는 대소문자를 구분하며 공백과 제어문자를 거부한다. `simulation` 환경은 전용 `broker_id="simulation"`만 사용한다. 실전·증권사 모의에서 이 ID를 사용할 수 없다.
- `ok`는 0 이상의 정수 잔고만 허용한다. 음수는 이 계약에서 해석이 정해지지 않아 거부한다. 0원으로 보정하지 않는다.
- 오류 원문이 결과에 섞이지 않도록 `partial`은 `incomplete`, `unavailable`은 `timeout` 또는 `query_failed`만 허용한다. `missing`은 응답이 없을 때 집계가 부여한다.

## API-001 가상 잔고 조회

`backend.brokers`의 `VirtualReply(scope, observed_at, outcome, payload=None)`에 가상 응답 하나를 넘긴다. `query_balances(expected_scopes, replies)`는 한 회차를 대조한 `BalanceSummary`를 반환한다. `paper`와 `live`는 시험용 분류다. 두 환경 모두 실제 연결이나 주문 경로가 없다.

| 가상 연결 | 예시에서 참고한 요약 필드 | 별도로 더하지 않는 값 |
|---|---|---|
| `kis` | [한국투자 국내주식 잔고 조회](https://github.com/tyeon93/open-trading-api/blob/main/examples_llm/domestic_stock/inquire_balance/chk_inquire_balance.py)의 `output2[0].tot_evlu_amt` 총평가금액 | 예수금 `dnca_tot_amt` |
| `nh` | [NH PLUG 국내주식 잔고 조회](https://github.com/tyeon93/nhplug-sdk/blob/main/snippets/krstock/balance/chk_balance.py)의 `Output_0.tot_aet_amt` 총자산 | 예수금 `dca` |

두 필드는 가상 합계 시험용이다. 실제 평가 기준의 일치 여부와 주문 가능액은 확인하지 않았다. 합계를 읽을 때 0 이상의 정수나 ASCII 숫자 문자열만 허용한다. 한 응답에 `output2`와 `Output_0`가 함께 있으면 어느 계좌의 요약인지 모호하므로 `query_failed`로 처리한다. 응답 원문을 보관하지 않는다.

| 시험 입력 | 공통 계약 결과 |
|---|---|
| `ok`와 올바른 단일 요약 | 정상 금액 |
| `ok`이나 금액이 잘못됐거나 요약이 없거나 모호함 | `unavailable` · `query_failed` |
| `partial` | `partial` · `incomplete` |
| `timeout`, `failed` | 각각 `unavailable` · `timeout`, `unavailable` · `query_failed` |
| 요청 계좌에 응답 없음 | `missing` |

[한국투자 연속 조회 예제](https://github.com/tyeon93/open-trading-api/blob/main/examples_llm/domestic_stock/inquire_balance/inquire_balance.py)와 [NH PLUG의 업무 응답·연속 조회 설명](https://github.com/tyeon93/nhplug-sdk/blob/main/README.md)을 참고했다. 가상 입력 작성자가 업무 성공과 마지막 페이지까지 확인한 상황에만 `ok`를 지정한다. NH의 `rsp_cd` 하나로 성공을 추정하지 않는다. 실제 응답 코드와 연속 조회 헤더 해석, 인증 및 호출은 API-001에 포함하지 않는다.

## SEC-001 가상 권한과 승인

- `backend.security.CredentialRef(scope, expires_at, status="unknown", read_allowed=False)`는 내부에서 참조 ID를 만든다. 키·토큰 입력란이 없고 브라우저 만료 일정과 분리한다. 호출자가 현재 시점의 가상 상태를 제공한다.
- `is_allowed(ref, scope, "read", now=at)`는 동일한 환경·증권사·계좌에 명시적 조회 권한이 있고 `active`이며 만료 시각 전일 때만 참이다. 시각은 시간대를 포함해야 한다. 대상은 `kis`·`nh`의 `paper`·`live` 가상 범위다. 주문·출금 등 다른 동작은 항상 거부한다.
- `ApprovalBook.open`은 한 계좌·정책 버전·유효 기간의 가상 검토 요청을 만든다. `decide`에서 인증과 범위를 확인하고, 연결 단절·시간 범위 이탈·정책 버전 변경·조건 상실 시 대기 요청을 무효화한다. 동일 객체 안에서 최초 유효 결정만 `recorded=True`다. 중복 제출 시 기존 결과를 반환하며 권한과 설정은 바뀌지 않는다.
- 승인 기록은 프로세스 메모리 안에서만 유지한다. 새 객체에서는 이전 요청 ID를 거부한다. 실제 인증, 기기 간 동기화, 내구성 있는 감사 기록은 검증 범위 밖이다.

## INT-001 오프라인 잔고 검토

프로젝트 루트에서 실행할 수 있는 가상 예시다. `sample_settings()`에는 별칭이 같은 두 모의 계좌와 별도 실전 분류 계좌가 들어 있다. 실전 분류도 가상 자료다.

```python
from datetime import datetime, timedelta, timezone
from backend.api import review_balances
from backend.brokers import VirtualReply
from backend.database import SettingsStore
from backend.security import CredentialRef
from tests.integration.test_account_scopes import sample_settings

at = datetime(2026, 12, 29, tzinfo=timezone.utc)
with SettingsStore() as store:
    plans = store.migrate("demo", sample_settings()).accounts
    a, b = (p.scope for p in plans if p.scope.environment == "paper")
    refs = [CredentialRef(s, at + timedelta(minutes=1), "active", True) for s in (a, b)]
    replies = [
        VirtualReply(a, at, "ok", {"output2": [{"tot_evlu_amt": "0"}]}),
        VirtualReply(b, at, "timeout"),
    ]
    result = review_balances(store, "demo", "paper", refs, replies, started_at=at, now=at)

assert result.status == "partial" and result.summary.total_krw is None
assert result.summary.snapshots[0].balance_krw == 0
assert result.reasons == ((b, "timeout"),)
assert not result.order_allowed and not result.risk_increase_allowed
```

### 입력과 판정

- 저장된 원본 한 건과 환경 하나(`paper` 또는 `live`)를 명시한다. 해당 환경의 모든 계좌가 집계 대상이다. `credentials`와 `replies`는 리스트 또는 튜플로 넘긴다. 원본 미등록, 빈 대상, 범위 밖 입력, 계좌별 중복 참조·응답은 거부한다.
- 호출자가 시간대가 있는 회차 시작 시각 `started_at`과 판정 시각 `now`를 지정한다. UTC 기준 양 끝을 포함한 구간 밖의 응답이나 역전된 구간은 거부한다. 허용 지연 시간은 따로 정하지 않았다. 시간 구간이 겹치면 호출자가 회차별 응답을 구분해야 한다.
- 수기 일정이나 승인 결과로 조회 권한을 부여하지 않는다. 일정 연결 보류는 계획 정보로 유지한다. 실제 판정에는 `now` 시점의 가상 인증 참조를 사용한다. 미지원 증권사에는 인증 참조와 응답을 만들지 않는다.

| `BalanceReview` 결과 | 의미 |
|---|---|
| `summary` | 전체 계좌 기준의 `BalanceSummary`. 허용된 스냅샷만 담고 모든 계좌가 정상일 때만 원 단위 합계를 제공한다. |
| `reasons` | 저장 순서의 계좌별 사유. 공통 집계에서 응답이 없는 `missing` 중 인증 만료·권한 미확인은 `read_denied`, KB·신한은 `unsupported_broker`로 구분한다. 조회 실패·시간 초과·부분 응답은 기존 코드를 유지한다. |
| `status` | 모두 정상은 `complete`, 그 외 정상 또는 부분 응답이 하나라도 있으면 `partial`, 나머지는 `unavailable`이다. |
| `order_blocks` | 항상 `orders_disabled`가 있으며 합계 미확인이면 `balance_incomplete`가 추가된다. |
| `order_allowed`, `risk_increase_allowed` | 두 값은 항상 `False`다. |

## 후속 계약

| 경로 | 전달 항목 | 수신 측 확인 |
|---|---|---|
| 시세 → 전략 | 상품 ID, 관측·수신·사용 가능 시각, 출처·버전 | 판단 이후 공개된 데이터 제외 |
| 전략 → 위험 | 결정 ID, 범위, 전략·모델 버전, 종목, 방향, 수량, 가격 근거, 유효 시각 | 직접 관리, 매수 제한, 정규장, 추가 매수 승인 |
| 위험 → 주문 | 결정 ID, 허용 수량, 한도별 사유, 정책 버전, 원장 시점, 승인 참조 | 전송 직전에 상태를 다시 평가. 수량 0 또는 불명은 전송 금지 |
| 주문 → 원장 | 결정·분할 ID, 전송 시도 ID, 증권사 주문·체결 ID, 상태, 누적량, 비용 | 접수와 체결을 구분하고 중복 통지·늦은 체결·취소 중 체결 대조 |
| 승인 화면 → 승인 서비스 | 요청 ID, 대상, 동작, 버전, 유효 조건과 결정 | 최초 유효 결정만 반영. 변경·만료·오프라인 요청은 재사용 금지 |

전송 상태 불명은 거절과 구분한다. 원계좌 대조 후에도 재개 승인 전에는 후속 주문을 잠근다. 후속 계약은 해당 작업에서 예시·오류·버전 호환성을 확정한다.
