"""체결 금액은 정수 원, 이동평균 원가와 이월 잔액은 유리수로 보존한다."""

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from backend.contracts import AccountScope


def integer(value: int, minimum: int = 0) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError("허용 범위의 정수가 필요합니다.")


def identifier(value: str) -> None:
    if type(value) is not str or not value or not value.isprintable() or " " in value:
        raise ValueError("유효한 내부 식별자가 필요합니다.")


def allocate_won(amount: int, weights: dict[str, int]) -> dict[str, int]:
    """체결 금액 또는 배당 권리 수량에 비례해 배분한다. 동률은 ID순이다."""
    integer(amount)
    if type(weights) is not dict or not weights:
        raise ValueError("배분 근거가 필요합니다.")
    for key, weight in weights.items():
        identifier(key)
        integer(weight, 1)
    total = sum(weights.values())
    parts = {key: divmod(amount * weight, total) for key, weight in weights.items()}
    result = {key: won for key, (won, _) in parts.items()}
    order = sorted(parts, key=lambda key: (-parts[key][1], key))
    for key in order[:amount - sum(result.values())]:
        result[key] += 1
    return result


@dataclass(frozen=True, slots=True)
class Entry:
    scope: AccountScope
    event_id: str
    at: datetime
    kind: str
    amount: int
    strategy: str | None = None  # 수동분은 개별 수동 거래 ID
    manual: bool = False
    symbol: str | None = None
    quantity: int = 0
    price: int = 0
    fee: int = 0
    tax: int = 0
    reference: str | None = None


@dataclass(frozen=True, slots=True)
class Position:
    quantity: int = 0
    cost: Fraction = Fraction()
    deferred_costs: Fraction = Fraction()
    realized_gross: Fraction = Fraction()
    costs: int = 0

    @property
    def average_price(self) -> Fraction:
        return self.cost / self.quantity if self.quantity else Fraction()

    @property
    def realized_net(self) -> Fraction:
        return self.realized_gross - self.costs + self.deferred_costs

    def unrealized(self, price: int) -> Fraction:
        integer(price)
        return self.quantity * price - self.cost

    def trading_net(self, price: int) -> Fraction:
        """최초 체결부터의 누계. 당월 실현 기준과 달리 발생 비용 전액을 뺀다."""
        return self.realized_gross + self.unrealized(price) - self.costs

    def apply(self, entry: Entry) -> "Position":
        quantity = entry.quantity
        charges = entry.fee + entry.tax
        if entry.kind == "buy":
            return Position(self.quantity + quantity, self.cost + entry.amount,
                            self.deferred_costs + charges, self.realized_gross,
                            self.costs + charges)
        if quantity > self.quantity:
            raise ValueError("해당 거래의 보유 수량을 초과했습니다.")
        remaining = Fraction(self.quantity - quantity, self.quantity)
        gross = (entry.price - self.average_price) * quantity
        return Position(self.quantity - quantity, self.cost * remaining,
                        self.deferred_costs * remaining, self.realized_gross + gross,
                        self.costs + charges)


@dataclass(frozen=True, slots=True)
class AllocationPolicy:
    """가상 비교값을 호출자가 모두 지정한다."""

    reinvest_pct: int
    operating_pct: int
    reserve_pct: int
    operating_cap: int
    reserve_cap: int

    def __post_init__(self) -> None:
        for value in (self.reinvest_pct, self.operating_pct, self.reserve_pct,
                      self.operating_cap, self.reserve_cap):
            integer(value)
        if self.reinvest_pct + self.operating_pct + self.reserve_pct != 100:
            raise ValueError("가상 배분 비율의 합은 100이어야 합니다.")


@dataclass(frozen=True, slots=True)
class Settlement:
    month: str
    policy: AllocationPolicy
    by_account: tuple[tuple[AccountScope, Fraction], ...]
    by_strategy: tuple[tuple[str | None, Fraction], ...]  # None은 공통 손익
    previous: Fraction
    reinvest: int
    operating: int
    reserve: int
    approved: bool = False
    extra_reinvest: int = 0

    @property
    def realized_net(self) -> Fraction:
        return sum((value for _, value in self.by_account), Fraction())

    @property
    def carry(self) -> Fraction:
        return self.previous + self.realized_net - self.allocated

    @property
    def allocated(self) -> int:
        return self.reinvest + self.operating + self.reserve + self.extra_reinvest
