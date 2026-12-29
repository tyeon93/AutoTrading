"""한 환경의 가상 사건을 계좌별 시간 순서로 처리하는 단일 작성자 원장."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from functools import wraps

from backend.contracts import AccountScope

from .models import AllocationPolicy, Entry, Position, Settlement, identifier, integer

KST = timezone(timedelta(hours=9))


def _notice(method):
    """사건을 만들기 전 형식 검사에서 실패해도 해당 계좌는 다시 대조해야 한다."""
    @wraps(method)
    def receive(self, scope, *args, **kwargs):
        self._account(scope)
        try:
            return method(self, scope, *args, **kwargs)
        except Exception:
            self._invalidate(scope)
            raise

    return receive


@dataclass(frozen=True, slots=True)
class _Funds:
    cash: int = 0
    manual: int = 0
    unassigned: int = 0

    @property
    def managed_cash(self) -> int:
        return self.cash - self.manual - self.unassigned


class Ledger:
    """가상 원장 하나가 한 환경의 전체 대상 계좌와 순차적인 월 마감을 관리한다."""

    def __init__(self, scopes: Sequence[AccountScope], month: str):
        scopes = tuple(scopes)
        if not scopes or any(type(s) is not AccountScope for s in scopes):
            raise ValueError("대상 계좌가 필요합니다.")
        if len(set(scopes)) != len(scopes) or len({s.environment for s in scopes}) != 1:
            raise ValueError("계좌 중복과 환경 혼합은 허용하지 않습니다.")
        if type(month) is not str or date.fromisoformat(month + "-01").isoformat()[:7] != month:
            raise ValueError("월은 YYYY-MM 형식이어야 합니다.")
        self._month = month
        self._funds = dict.fromkeys(scopes, _Funds())
        self._principal: dict[tuple[AccountScope, str], int] = {}
        self._trading_cash: dict[tuple[AccountScope, str], int] = {}
        self._positions: dict[tuple[AccountScope, str, str, bool], Position] = {}
        self._entries: dict[tuple[AccountScope, str], Entry] = {}
        self._last_at: dict[AccountScope, datetime] = {}
        self._confirmed: dict[tuple[AccountScope, str], Entry] = {}
        self._reconciled: set[AccountScope] = set()
        self._closures: set[tuple[AccountScope, str, str]] = set()
        self._net = defaultdict(Fraction)
        self._plan: Settlement | None = None
        self._closed: list[Settlement] = []
        self._operating = 0
        self._reserve = 0
        self._reinvested = 0

    @property
    def entries(self) -> tuple[Entry, ...]:
        return tuple(self._entries.values())

    @property
    def settlements(self) -> tuple[Settlement, ...]:
        return tuple(self._closed)

    @property
    def principal(self) -> int:
        return self._reinvested + sum(self._principal.values())

    def investment_basis(self, managed_nav: int | None) -> int | None:
        """동일 환경·시점의 운용 순자산이 별도로 확인된 경우의 기준액. 주문 권한은 없다."""
        if managed_nav is None or len(self._reconciled) != len(self._funds):
            return None
        if type(managed_nav) is not int:
            raise ValueError("운용 순자산은 원 단위 정수여야 합니다.")
        return max(0, min(self.principal, managed_nav))

    @property
    def carry(self) -> Fraction:
        return self._closed[-1].carry if self._closed else Fraction()

    @property
    def operating(self) -> int:
        return self._operating

    @property
    def reserve(self) -> int:
        return self._reserve

    def _account(self, scope: AccountScope) -> _Funds:
        if type(scope) is not AccountScope or scope not in self._funds:
            raise ValueError("대상 계좌가 아닙니다.")
        return self._funds[scope]

    def cash(self, scope: AccountScope) -> int:
        return self._account(scope).cash

    def unassigned(self, scope: AccountScope) -> int:
        return self._account(scope).unassigned

    def position(self, scope: AccountScope, symbol: str, strategy: str, *,
                 manual: bool = False) -> Position:
        self._account(scope)
        identifier(symbol)
        identifier(strategy)
        if type(manual) is not bool:
            raise ValueError("거래 귀속이 필요합니다.")
        return self._positions.get((scope, symbol, strategy, manual), Position())

    def _invalidate(self, scope: AccountScope) -> None:
        self._reconciled.discard(scope)
        self._plan = None

    def _new(self, entry: Entry) -> bool:
        scope = entry.scope
        identifier(entry.event_id)
        if type(entry.at) is not datetime or entry.at.utcoffset() is None:
            raise ValueError("시간대가 있는 사건 시각이 필요합니다.")
        previous = self._entries.get((scope, entry.event_id))
        if previous == entry:
            return False
        # 신규 통보와 상충하는 통보는 기록에 실패해도 직전 대조·승인안을 무효화한다.
        self._invalidate(scope)
        at = entry.at.astimezone(KST)
        if (previous is not None or at.date().isoformat()[:7] != self._month
                or at < self._last_at.get(scope, at)):
            raise ValueError("사건 ID 충돌 또는 순서 불일치로 재대조가 필요합니다.")
        return True

    def _record(self, entry: Entry, funds: _Funds, net: Fraction | int) -> None:
        scope = entry.scope
        others = sum(f.managed_cash for s, f in self._funds.items() if s != scope)
        operating = self.operating - (entry.amount if entry.kind == "operating_expense" else 0)
        if (min(funds.manual, funds.unassigned, funds.managed_cash, operating) < 0
                or others + funds.managed_cash < operating + self.reserve):
            raise ValueError("해당 원천의 가상 자금이 부족합니다.")
        if not entry.manual and entry.kind in ("allocate", "recover", "buy", "sell", "confirmed_costs"):
            # 계좌 현금이 충분해도 미배정 수익이나 다른 전략 원금으로 매수할 수 없다.
            key = (scope, entry.strategy)
            principal = self._principal.get(key, 0)
            cash = self._trading_cash.get(key, 0)
            if entry.kind == "allocate":
                principal += entry.amount
                cash += entry.amount
            else:
                cash += funds.cash - self.cash(scope)
                if entry.kind == "recover":
                    principal -= entry.amount
            if entry.kind in ("buy", "recover"):
                cost = sum(p.cost for (s, _, strategy, manual), p in self._positions.items()
                           if not manual and (s, strategy) == key)
                if cash < 0 or cost + (entry.amount if entry.kind == "buy" else 0) > principal:
                    raise ValueError("전략의 가상 승인액 또는 가용 현금이 부족합니다.")
            self._principal[key] = principal
            self._trading_cash[key] = cash
        self._operating = operating
        self._funds[scope] = funds
        self._entries[scope, entry.event_id] = entry
        self._last_at[scope] = entry.at.astimezone(KST)
        if not entry.manual and net:
            self._net[scope, entry.strategy] += net

    @_notice
    def cash_event(self, scope: AccountScope, event_id: str, at: datetime, kind: str,
                   amount: int, *, strategy: str | None = None, manual: bool = False) -> bool:
        """확인된 입출금 및 가상 승인 사건. 비용·배당은 귀속 확정액만 받는다.

        withdraw는 미배정(수동이면 수동 자금), recover는 승인 원금 회수다.
        interest는 계좌 공통, dividend는 권리 거래별로 입력한다.
        expense는 일반 비용, operating_expense는 운영비 적립분에서 지출한 비용이다.
        두 사건 모두 실제 지출만 기록하며 예비금은 사용하지 않는다.
        """
        integer(amount, 1)
        if type(kind) is not str or kind not in (
            "deposit", "withdraw", "allocate", "recover", "dividend", "interest", "expense",
            "operating_expense",
        ):
            raise ValueError("출처가 확인된 현금 사건이 필요합니다.")
        if type(manual) is not bool or (manual and kind not in ("deposit", "withdraw", "dividend")):
            raise ValueError("수동 거래 귀속이 유효하지 않습니다.")
        if kind in ("allocate", "recover", "dividend"):
            identifier(strategy)
        elif strategy is not None:
            raise ValueError("계좌 공통 사건에 전략을 지정할 수 없습니다.")
        entry = Entry(scope, event_id, at, kind, amount, strategy, manual)
        if not self._new(entry):
            return False
        funds = self._funds[scope]
        net = 0
        if kind == "allocate":
            funds = replace(funds, unassigned=funds.unassigned - amount)
        else:
            change = amount if kind in ("deposit", "interest", "dividend") else -amount
            funds = replace(funds, cash=funds.cash + change)
            if manual:
                funds = replace(funds, manual=funds.manual + change)
            elif kind in ("deposit", "withdraw"):
                funds = replace(funds, unassigned=funds.unassigned + change)
            elif kind != "recover":
                net = change
        self._record(entry, funds, net)
        return True

    def _trade(self, entry: Entry, before: Position, after: Position, change: int) -> None:
        funds = self._funds[entry.scope]
        funds = replace(funds, cash=funds.cash + change,
                        manual=funds.manual + (change if entry.manual else 0))
        self._record(entry, funds, after.realized_net - before.realized_net)
        self._positions[entry.scope, entry.symbol, entry.strategy, entry.manual] = after

    @_notice
    def fill(self, scope: AccountScope, event_id: str, at: datetime, side: str, symbol: str,
             strategy: str, quantity: int, price: int, *, fee: int = 0, tax: int = 0,
             manual: bool = False) -> bool:
        """각 체결의 증분 수량을 받는다. 수동분의 strategy는 별도 거래 ID다."""
        before = self.position(scope, symbol, strategy, manual=manual)
        if type(side) is not str or side not in ("buy", "sell"):
            raise ValueError("매수 또는 매도 구분이 필요합니다.")
        integer(quantity, 1)
        integer(price, 1)
        integer(fee)
        integer(tax)
        entry = Entry(scope, event_id, at, side, quantity * price, strategy, manual,
                      symbol, quantity, price, fee, tax)
        if not self._new(entry):
            return False
        if manual and before.quantity == 0 and (scope, symbol, strategy, True) in self._positions:
            raise ValueError("수동 재매수에는 새 거래 ID가 필요합니다.")
        change = (entry.amount if side == "sell" else -entry.amount) - fee - tax
        self._trade(entry, before, before.apply(entry), change)
        return True

    @_notice
    def confirm_costs(self, scope: AccountScope, event_id: str, at: datetime,
                      fill_id: str, *, fee: int, tax: int) -> bool:
        """확정 수수료·세금을 한 번 정정한다. 기매도분과 잔여분을 다시 나눈다."""
        identifier(fill_id)
        integer(fee)
        integer(tax)
        original = self._entries.get((scope, fill_id))
        if original is None or original.kind not in ("buy", "sell"):
            raise ValueError("원체결을 찾을 수 없습니다.")
        delta = fee + tax - original.fee - original.tax
        entry = Entry(scope, event_id, at, "confirmed_costs", delta,
                      original.strategy, original.manual, original.symbol,
                      fee=fee, tax=tax, reference=fill_id)
        if not self._new(entry):
            return False
        if (scope, fill_id) in self._confirmed:
            previous = self._confirmed[scope, fill_id]
            if (previous.fee, previous.tax) == (fee, tax):
                return False
            raise ValueError("상이한 확정 비용은 재대조해야 합니다.")
        before = self.position(scope, entry.symbol, entry.strategy, manual=entry.manual)
        after = Position()
        for fill in self._entries.values():
            if (fill.scope != scope or fill.symbol != entry.symbol or fill.strategy != entry.strategy
                    or fill.manual != entry.manual or fill.kind not in ("buy", "sell")):
                continue
            corrected = entry if fill is original else self._confirmed.get((scope, fill.event_id))
            if corrected is not None:
                fill = replace(fill, fee=corrected.fee, tax=corrected.tax)
            after = after.apply(fill)
        self._trade(entry, before, after, -delta)
        self._confirmed[scope, fill_id] = entry
        return True

    def quantities(self, scope: AccountScope, *, automatic_only: bool = False) -> dict[str, int]:
        """대조용 현재 수량. 자동분 조회는 대조가 끝났을 때만 제공한다."""
        self._account(scope)
        if type(automatic_only) is not bool or (automatic_only and scope not in self._reconciled):
            raise ValueError("대조 완료 여부를 확인해야 합니다.")
        quantities = defaultdict(int)
        for (owner, symbol, _, manual), position in self._positions.items():
            if owner == scope and position.quantity and not (automatic_only and manual):
                quantities[symbol] += position.quantity
        return dict(quantities)

    def reconcile(self, scope: AccountScope, cash: int | None,
                  quantities: dict[str, int] | None, *, pending: bool = False) -> bool:
        """동일 시점의 가상 현금·잔량과 대조한다. 미확인·미체결은 마감을 보류한다."""
        self._account(scope)
        self._invalidate(scope)
        if pending is not False or cash is None or quantities is None:
            return False
        integer(cash)
        if type(quantities) is not dict:
            raise ValueError("잔량 자료가 필요합니다.")
        for symbol, quantity in quantities.items():
            identifier(symbol)
            integer(quantity)
        actual = {symbol: q for symbol, q in quantities.items() if q}
        if cash != self.cash(scope) or actual != self.quantities(scope):
            return False
        self._reconciled.add(scope)
        for (owner, symbol, trade_id, manual), position in self._positions.items():
            if owner == scope and manual and position.quantity == 0:
                self._closures.add((scope, symbol, trade_id))
        return True

    @property
    def manual_closures(self) -> frozenset[tuple[AccountScope, str, str]]:
        """대조를 통과한 수동 전량 매도 이력. 알림이나 목록 해제 동작은 없다."""
        return frozenset(self._closures)

    def preview(self, policy: AllocationPolicy) -> Settlement:
        if type(policy) is not AllocationPolicy or len(self._reconciled) != len(self._funds):
            raise ValueError("가상 배분 조건과 전체 계좌 대조가 필요합니다.")
        accounts = dict.fromkeys(self._funds, Fraction())
        strategies = defaultdict(Fraction)
        for (scope, strategy), net in self._net.items():
            accounts[scope] += net
            strategies[strategy] += net
        # 정수 원 미만과 상한 초과분은 승인 전까지 이월한다.
        balance = max(0, int(self.carry + sum(accounts.values())))
        self._plan = Settlement(
            self._month, policy, tuple(accounts.items()), tuple(strategies.items()), self.carry,
            balance * policy.reinvest_pct // 100,
            min(balance * policy.operating_pct // 100, max(0, policy.operating_cap - self.operating)),
            min(balance * policy.reserve_pct // 100, max(0, policy.reserve_cap - self.reserve)),
        )
        return self._plan

    def close(self, plan: Settlement, *, approve: bool, risk_ok: bool = False,
              available_krw: int | None = None, approve_excess: bool = False) -> Settlement:
        """승인 직전 위험·미실현 손실 점검 결과와 사용 가능액을 다시 받는다."""
        if type(plan) is not Settlement or plan is not self._plan:
            raise ValueError("현재 원장에 대한 최신 제안이 필요합니다.")
        if type(approve) is not bool or type(approve_excess) is not bool:
            raise ValueError("승인 여부가 명확해야 합니다.")
        if approve:
            if risk_ok is not True or available_krw is None:
                raise ValueError("위험 및 가용 자금 확인이 필요합니다.")
            integer(available_krw)
            extra = max(0, int(plan.carry)) if approve_excess else 0
            result = replace(plan, approved=True, extra_reinvest=extra)
            managed = sum(f.managed_cash for f in self._funds.values())
            if result.allocated <= 0 or result.allocated > min(
                available_krw, managed - self.operating - self.reserve
            ):
                raise ValueError("승인 가능한 금액이 아닙니다.")
        else:
            if approve_excess:
                raise ValueError("기본안 보류 중 초과분은 승인할 수 없습니다.")
            result = replace(plan, reinvest=0, operating=0, reserve=0)
        first = date.fromisoformat(self._month + "-01")
        self._month = (first.replace(day=28) + timedelta(days=4)).isoformat()[:7]
        self._reinvested += result.reinvest + result.extra_reinvest
        self._operating += result.operating
        self._reserve += result.reserve
        self._closed.append(result)
        self._plan = None
        self._reconciled.clear()
        self._net.clear()
        return result
