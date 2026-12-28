"""한 조회 회차의 가상 입력을 공통 잔고 계약으로 변환한다."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from backend.contracts import AccountScope, BalanceSnapshot, BalanceSummary


def _check_scope(scope: AccountScope) -> None:
    if type(scope) is not AccountScope:
        raise TypeError("가상 조회에 계좌 범위가 필요합니다.")
    if scope.broker_id not in ("kis", "nh"):
        raise ValueError("지원하지 않는 가상 조회 연결입니다.")


def _balance_krw(broker_id: str, payload: object) -> int | None:
    """예수금을 더하지 않고 증권사별 요약의 단일 합계만 읽는다."""
    if type(payload) is not dict:
        return None
    if "output2" in payload and "Output_0" in payload:
        return None  # 두 증권사의 요약이 섞이면 어느 계좌의 금액인지 확정할 수 없다.
    if broker_id == "kis":
        rows = payload.get("output2")
        if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
            return None
        value = rows[0].get("tot_evlu_amt")
    else:
        summary = payload.get("Output_0")
        if type(summary) is not dict:
            return None
        value = summary.get("tot_aet_amt")

    if type(value) is int and value >= 0:
        return value
    if type(value) is str and value.isascii() and value.isdecimal():
        try:
            return int(value)
        except ValueError:  # Python의 정수 변환 자릿수 제한 초과
            return None
    return None


@dataclass(frozen=True, slots=True)
class VirtualReply:
    """가상 결과를 생성 시점에 정규화하고 응답 원문은 보관하지 않는다.

    outcome은 시험에서 명시한다. ok는 업무 성공과 마지막 페이지까지 확인한
    경우이며, 연속조회 미완료는 partial이다. 실제 응답 코드 판정은 하지 않는다.
    """

    snapshot: BalanceSnapshot

    def __init__(
        self,
        scope: AccountScope,
        observed_at: datetime,
        outcome: Literal["ok", "partial", "timeout", "failed"],
        payload: object = None,
    ) -> None:
        _check_scope(scope)
        if type(outcome) is not str or outcome not in ("ok", "partial", "timeout", "failed"):
            raise ValueError("가상 조회 결과 분류가 올바르지 않습니다.")

        amount = _balance_krw(scope.broker_id, payload) if outcome == "ok" else None
        if amount is not None:
            result = BalanceSnapshot(scope, "ok", observed_at, amount)
        elif outcome == "partial":
            result = BalanceSnapshot(scope, "partial", observed_at, error_code="incomplete")
        else:
            code = "timeout" if outcome == "timeout" else "query_failed"
            result = BalanceSnapshot(scope, "unavailable", observed_at, error_code=code)
        object.__setattr__(self, "snapshot", result)


def query_balances(
    expected_scopes: Sequence[AccountScope],
    replies: Sequence[VirtualReply],
) -> BalanceSummary:
    """한 회차의 요청과 가상 응답을 대조한다. 무응답 계좌는 replies에서 뺀다."""
    if not isinstance(replies, Sequence) or isinstance(replies, (str, bytes, bytearray)):
        raise TypeError("가상 응답 목록이 필요합니다.")
    snapshots = []
    for reply in replies:
        if type(reply) is not VirtualReply:
            raise TypeError("가상 응답 형식이 올바르지 않습니다.")
        snapshots.append(reply.snapshot)
    summary = BalanceSummary(expected_scopes, snapshots)
    for scope in summary.expected_scopes:
        _check_scope(scope)
    return summary
