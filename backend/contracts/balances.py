"""계좌 범위와 한 번의 잔고 조회 결과를 검증한다."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, TypeVar


@dataclass(frozen=True, slots=True)
class AccountScope:
    environment: Literal["live", "paper", "simulation"]
    broker_id: str
    account_id: str

    def __post_init__(self) -> None:
        if (
            type(self.environment) is not str
            or self.environment not in ("live", "paper", "simulation")
        ):
            raise ValueError("알 수 없는 조회 환경입니다.")
        for identifier in (self.broker_id, self.account_id):
            if (
                type(identifier) is not str
                or not identifier
                or not identifier.isprintable()
                or " " in identifier
            ):
                raise ValueError("공백과 제어문자가 없는 내부 식별자가 필요합니다.")
        if (self.environment == "simulation") != (self.broker_id == "simulation"):
            raise ValueError("내부 가상 환경과 전용 연결이 일치해야 합니다.")


@dataclass(frozen=True, slots=True)
class BalanceSnapshot:
    scope: AccountScope
    status: Literal["ok", "partial", "unavailable"]
    observed_at: datetime
    balance_krw: int | None = None
    error_code: str | None = None

    def __post_init__(self) -> None:
        if type(self.scope) is not AccountScope:
            raise TypeError("계좌 범위가 필요합니다.")
        if type(self.observed_at) is not datetime:
            raise TypeError("수집 시각은 datetime이어야 합니다.")
        try:
            offset = self.observed_at.utcoffset()
        except (NotImplementedError, TypeError, ValueError, OverflowError):
            raise ValueError("유효한 수집 시각의 시간대가 필요합니다.") from None
        if offset is None:
            raise ValueError("시간대가 있는 수집 시각이 필요합니다.")
        if type(self.status) is not str:
            raise TypeError("조회 상태는 문자열이어야 합니다.")
        if self.status == "ok":
            if type(self.balance_krw) is not int or self.balance_krw < 0:
                raise ValueError("정상 잔고는 0원 이상의 원 단위 정수여야 합니다.")
            if self.error_code is not None:
                raise ValueError("정상 응답에는 오류 코드가 없어야 합니다.")
            return

        if self.balance_krw is not None:
            raise ValueError("미확인 잔고에 금액을 지정할 수 없습니다.")
        if type(self.error_code) is not str or (self.status, self.error_code) not in (
            ("partial", "incomplete"),
            ("unavailable", "timeout"),
            ("unavailable", "query_failed"),
        ):
            raise ValueError("허용된 조회 상태와 오류 코드가 필요합니다.")


_T = TypeVar("_T")


def _items(values: Sequence[_T], item_type: type[_T]) -> tuple[_T, ...]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        raise TypeError("요청과 응답은 순서가 있는 목록이어야 합니다.")
    items = tuple(values)
    if any(type(item) is not item_type for item in items):
        raise TypeError("요청 또는 응답 항목의 형식이 올바르지 않습니다.")
    return items


@dataclass(frozen=True, slots=True)
class BalanceSummary:
    """요청 순서로 미확인 사유를 남기고 모든 계좌가 정상일 때만 합계를 확정한다."""

    expected_scopes: tuple[AccountScope, ...]
    snapshots: tuple[BalanceSnapshot, ...]
    total_krw: int | None = field(init=False)
    reasons: tuple[tuple[AccountScope, str], ...] = field(init=False)

    def __init__(
        self,
        expected_scopes: Sequence[AccountScope],
        snapshots: Sequence[BalanceSnapshot],
    ) -> None:
        scopes = _items(expected_scopes, AccountScope)
        responses = _items(snapshots, BalanceSnapshot)
        expected = set(scopes)
        if not scopes or len(expected) != len(scopes):
            raise ValueError("조회 요청이 비었거나 계좌 범위가 중복되었습니다.")
        if len({scope.environment for scope in scopes}) != 1:
            raise ValueError("조회 환경을 혼합할 수 없습니다.")

        by_scope = {}
        for response in responses:
            if response.scope not in expected or response.scope in by_scope:
                raise ValueError("요청 범위 밖의 응답이거나 중복 응답입니다.")
            by_scope[response.scope] = response

        total = 0
        reasons = []
        for scope in scopes:
            response = by_scope.get(scope)
            if response is None:
                reasons.append((scope, "missing"))
            elif response.balance_krw is not None:
                total += response.balance_krw
            else:
                reasons.append((scope, response.error_code))

        object.__setattr__(self, "expected_scopes", scopes)
        object.__setattr__(self, "snapshots", responses)
        object.__setattr__(self, "reasons", tuple(reasons))
        object.__setattr__(self, "total_krw", None if reasons else total)

    @property
    def complete(self) -> bool:
        return not self.reasons
