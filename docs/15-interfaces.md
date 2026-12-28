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

## 후속 계약

| 경로 | 전달 항목 | 수신 측 확인 |
|---|---|---|
| 시세 → 전략 | 상품 ID, 관측·수신·사용 가능 시각, 출처·버전 | 판단 이후 공개된 데이터 제외 |
| 전략 → 위험 | 결정 ID, 범위, 전략·모델 버전, 종목, 방향, 수량, 가격 근거, 유효 시각 | 직접 관리, 매수 제한, 정규장, 추가 매수 승인 |
| 위험 → 주문 | 결정 ID, 허용 수량, 한도별 사유, 정책 버전, 원장 시점, 승인 참조 | 전송 직전에 상태를 다시 평가. 수량 0 또는 불명은 전송 금지 |
| 주문 → 원장 | 결정·분할 ID, 전송 시도 ID, 증권사 주문·체결 ID, 상태, 누적량, 비용 | 접수와 체결을 구분하고 중복 통지·늦은 체결·취소 중 체결 대조 |
| 승인 화면 → 승인 서비스 | 요청 ID, 대상, 동작, 버전, 유효 조건과 결정 | 최초 유효 결정만 반영. 변경·만료·오프라인 요청은 재사용 금지 |

전송 상태 불명은 거절과 구분한다. 원계좌 대조 후에도 재개 승인 전에는 후속 주문을 잠근다. 후속 계약은 해당 작업에서 예시·오류·버전 호환성을 확정한다.
