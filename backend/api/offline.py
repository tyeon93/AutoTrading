"""INT-001·API-002 · 저장된 한 환경의 계좌 전체를 기준으로 가상 조회를 판정한다."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, TypeVar

from backend import brokers, security
from backend.contracts import AccountScope, BalanceSummary
from backend.database import SettingsStore


_SUPPORTED_BROKERS = ("kis", "nh")


@dataclass(frozen=True, slots=True)
class BalanceReview:
    """조회에 성공해도 주문이나 위험 확대 권한을 부여하지 않는다."""

    summary: BalanceSummary
    reasons: tuple[tuple[AccountScope, str], ...]

    def __post_init__(self) -> None:
        if type(self.summary) is not BalanceSummary or type(self.reasons) is not tuple:
            raise TypeError("잔고 집계와 불변 사유 목록이 필요합니다.")
        if len(self.reasons) != len(self.summary.reasons):
            raise ValueError("집계와 미확인 사유의 개수가 다릅니다.")
        for reason, (scope, code) in zip(self.reasons, self.summary.reasons):
            if type(reason) is not tuple or len(reason) != 2:
                raise TypeError("계좌 범위와 분류 코드의 쌍이 필요합니다.")
            account, detail = reason
            # 스냅샷이 없는 계좌만 조회 차단 사유로 구체화할 수 있다.
            allowed = (code,)
            if code == "missing":
                allowed = (
                    ("missing", "read_denied")
                    if scope.broker_id in _SUPPORTED_BROKERS
                    else ("unsupported_broker",)
                )
            if type(account) is not AccountScope or account != scope:
                raise ValueError("집계와 미확인 계좌의 범위 또는 순서가 다릅니다.")
            if type(detail) is not str or detail not in allowed:
                raise ValueError("집계와 미확인 사유가 일치하지 않습니다.")

    @property
    def status(self) -> Literal["complete", "partial", "unavailable"]:
        if self.summary.complete:
            return "complete"
        if any(s.status in ("ok", "partial") for s in self.summary.snapshots):
            return "partial"
        return "unavailable"

    @property
    def order_allowed(self) -> Literal[False]:
        return False

    @property
    def risk_increase_allowed(self) -> Literal[False]:
        return False

    @property
    def order_blocks(self) -> tuple[str, ...]:
        if self.summary.complete:
            return ("orders_disabled",)
        return ("orders_disabled", "balance_incomplete")


def _utc(value: datetime) -> datetime:
    if type(value) is datetime:
        try:
            offset = value.utcoffset()
            if offset is not None:
                return value.replace(tzinfo=timezone.utc) - offset
        except Exception:
            # 사용자 정의 tzinfo가 발생시킨 예외 원문도 외부로 전달하지 않는다.
            pass
    raise ValueError("시간대가 확인되는 조회 시각이 필요합니다.")


_T = TypeVar("_T", security.CredentialRef, brokers.VirtualReply)


def _by_scope(
    items: list[_T] | tuple[_T, ...], kind: type[_T], expected: set[AccountScope]
) -> dict[AccountScope, _T]:
    if type(items) not in (list, tuple):
        raise TypeError("가상 인증 참조와 응답은 목록이나 튜플로 전달해야 합니다.")
    indexed = {}
    for item in items:
        if type(item) is not kind:
            raise TypeError("가상 인증 참조 또는 응답의 형식이 올바르지 않습니다.")
        scope = item.scope if type(item) is security.CredentialRef else item.snapshot.scope
        if scope not in expected or scope in indexed:
            raise ValueError("조회 범위 밖이거나 중복된 인증 참조 또는 응답입니다.")
        indexed[scope] = item
    return indexed


@dataclass(frozen=True, slots=True)
class _ReviewScope:
    scopes: tuple[AccountScope, ...]
    blocked: dict[AccountScope, str]
    start: datetime
    end: datetime

    def check_time(self, observed_at: datetime) -> None:
        if not self.start <= _utc(observed_at) <= self.end:
            raise ValueError("현재 조회 회차에 속하지 않는 응답입니다.")

    def summarize(self, responses: dict[AccountScope, brokers.VirtualReply]) -> BalanceReview:
        readable = [s for s in self.scopes if s not in self.blocked]
        snapshots = ()
        if readable:
            visible = [responses[s] for s in readable if s in responses]
            snapshots = brokers.query_balances(readable, visible).snapshots
        # 차단된 계좌도 합계의 필수 범위다.
        summary = BalanceSummary(self.scopes, snapshots)
        reasons = tuple((s, self.blocked.get(s, code)) for s, code in summary.reasons)
        return BalanceReview(summary, reasons)


def _prepare(
    store: SettingsStore,
    source_id: str,
    environment: Literal["paper", "live"],
    credentials: list[security.CredentialRef] | tuple[security.CredentialRef, ...],
    started_at: datetime,
    now: datetime,
) -> _ReviewScope:
    if type(store) is not SettingsStore:
        raise TypeError("가상 설정 저장소가 필요합니다.")
    if type(environment) is not str or environment not in ("paper", "live"):
        raise ValueError("실전 또는 모의 조회 환경을 명시해야 합니다.")
    start, end = _utc(started_at), _utc(now)
    if start > end:
        raise ValueError("조회 시작 시각이 현재 시각보다 늦습니다.")

    try:
        settings = store.load(source_id)
    except sqlite3.Error:
        raise ValueError("가상 설정 저장소에서 계좌 범위를 확인할 수 없습니다.") from None
    if settings is None:
        raise ValueError("등록된 설정을 찾을 수 없습니다.")
    scopes = tuple(p.scope for p in settings.accounts if p.scope.environment == environment)
    if not scopes:
        raise ValueError("선택한 환경에 조회할 계좌가 없습니다.")

    refs = _by_scope(credentials, security.CredentialRef, set(scopes))
    blocked = {}
    for scope in scopes:
        if scope.broker_id not in _SUPPORTED_BROKERS:
            blocked[scope] = "unsupported_broker"
        elif not security.is_allowed(refs.get(scope), scope, "read", now=end):
            blocked[scope] = "read_denied"
    return _ReviewScope(scopes, blocked, start, end)


def review_balances(
    store: SettingsStore,
    source_id: str,
    environment: Literal["paper", "live"],
    credentials: list[security.CredentialRef] | tuple[security.CredentialRef, ...],
    replies: list[brokers.VirtualReply] | tuple[brokers.VirtualReply, ...],
    *,
    started_at: datetime,
    now: datetime,
) -> BalanceReview:
    """조회 회차와 범위를 대조한 뒤 읽기 권한이 있는 계좌만 가상 조회한다."""
    review = _prepare(store, source_id, environment, credentials, started_at, now)
    responses = _by_scope(replies, brokers.VirtualReply, set(review.scopes))
    for reply in responses.values():
        review.check_time(reply.snapshot.observed_at)
    return review.summarize(responses)


def review_pages(
    store: SettingsStore,
    source_id: str,
    environment: Literal["paper", "live"],
    credentials: list[security.CredentialRef] | tuple[security.CredentialRef, ...],
    pages: list[brokers.BalancePage] | tuple[brokers.BalancePage, ...],
    *,
    round_id: str,
    started_at: datetime,
    now: datetime,
) -> BalanceReview:
    """한 회차의 가상 연속 응답 중 허용된 계좌만 증권사별로 처리한다."""
    review = _prepare(store, source_id, environment, credentials, started_at, now)
    if type(round_id) is not str or not round_id.strip() or not round_id.isprintable():
        raise ValueError("조회 회차 식별자가 필요합니다.")
    if type(pages) not in (tuple, list):
        raise TypeError("가상 페이지 목록이나 튜플이 필요합니다.")
    grouped: dict[AccountScope, list[brokers.BalancePage]] = {}
    expected = set(review.scopes)
    for page in pages:
        if type(page) is not brokers.BalancePage:
            raise TypeError("가상 잔고 페이지가 필요합니다.")
        if page.round_id != round_id or page.scope not in expected:
            raise ValueError("조회 회차 또는 계좌 범위가 일치하지 않습니다.")
        review.check_time(page.observed_at)
        group = grouped.setdefault(page.scope, [])
        if page.number != len(group) + 1:
            raise ValueError("계좌별 조회 페이지가 중복되거나 순서가 맞지 않습니다.")
        group.append(page)
    return review.summarize({
        scope: brokers.normalize_pages(group)
        for scope, group in grouped.items() if scope not in review.blocked
    })
