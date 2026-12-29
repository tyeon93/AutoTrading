"""OPS-001. 입력받은 가상 시각과 점검 결과로만 판단한다. 주문·전원 실행 경로는 없다."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from enum import Enum

KST = timezone(timedelta(hours=9))


def local_time(value: datetime) -> datetime:
    if type(value) is not datetime or value.utcoffset() is None:
        raise ValueError("시간대가 명시된 가상 시각이 필요합니다.")
    return value.astimezone(KST)


class Task(Enum):
    TRAINING = "training"
    BACKTEST = "backtest"
    COLLECTION = "collection"
    RECONCILIATION = "reconciliation"
    BACKUP = "backup"
    ORDER = "order"


class Fault(Enum):
    NETWORK = "network"
    API = "api"
    CRASH = "crash"
    UNKNOWN_ORDER = "unknown_order"
    DATA_CORRUPTION = "data_corruption"
    TRAINING = "training"
    STORAGE = "storage"


@dataclass(frozen=True, slots=True, kw_only=True)
class Extension:
    """가동 요일 기준 다음 날 마감. 연장을 끄려면 until=time(0)을 지정한다."""

    until: time = time(2)
    tasks: frozenset[Task] = frozenset({Task.TRAINING, Task.BACKTEST})

    def __post_init__(self) -> None:
        if type(self.until) is not time or self.until.tzinfo is not None or self.until > time(2):
            raise ValueError("연장 마감은 한국시간 자정부터 02시까지입니다.")
        if type(self.tasks) is not frozenset or not self.tasks <= {Task.TRAINING, Task.BACKTEST}:
            raise ValueError("진행 중인 학습과 백테스트만 연장할 수 있습니다.")


@dataclass(frozen=True, slots=True, kw_only=True)
class ShutdownChecks:
    post_market_done: bool = False
    mandatory_done: bool = False
    research_done: bool = False
    pc_idle: bool = False
    orders_resolved: bool = False
    holdings_approved: bool = False
    accounts_reconciled: bool = False
    saved: bool = False
    backup_verified: bool = False
    # 자정 전에 이미 진행 중이던 작업에만 연장 적용
    ongoing_at_midnight: Task | None = None
    stopped_and_checkpoint_verified: bool = False


@dataclass(frozen=True, slots=True)
class ShutdownDecision:
    deadline: datetime
    stop_research: bool
    blockers: tuple[str, ...]

    @property
    def can_shutdown(self) -> bool:
        return not self.blockers


def assess_shutdown(
    started_at: datetime, now: datetime, checks: ShutdownChecks,
    *, extensions: Mapping[int, Extension] | None = None,
) -> ShutdownDecision:
    start, current = local_time(started_at), local_time(now)
    if current < start or type(checks) is not ShutdownChecks:
        raise ValueError("가동 이후 시각과 종료 점검이 필요합니다.")
    if extensions is not None and (
        not isinstance(extensions, Mapping) or any(
            type(day) is not int or day not in range(7) or type(value) is not Extension
            for day, value in extensions.items()
        )
    ):
        raise ValueError("요일별 연장 설정이 잘못됐습니다.")
    schedule = (extensions or {}).get(start.weekday(), Extension())
    until = schedule.until if checks.ongoing_at_midnight in schedule.tasks else time(0)
    deadline = datetime.combine(start.date() + timedelta(days=1), until, KST)
    stop = checks.research_done is not True and current >= deadline
    required = [
        "post_market_done", "mandatory_done", "pc_idle", "orders_resolved",
        "holdings_approved", "accounts_reconciled", "saved", "backup_verified",
    ]
    required.append("stopped_and_checkpoint_verified" if stop else "research_done")
    return ShutdownDecision(deadline, stop, tuple(k for k in required if getattr(checks, k) is not True))


@dataclass(frozen=True, slots=True, kw_only=True)
class RecoveryChecks:
    """장애 직전 승인된 범위 전체에 대한 가상 대조 결과. 미확인은 통과로 보지 않는다."""

    previously_authorized: bool = False
    authenticated: bool = False
    quotes_fresh: bool = False
    orders_matched: bool = False
    fills_matched: bool = False
    balances_matched: bool = False
    gaps_restored: bool = False
    risk_monitored: bool = False
    limits_checked: bool = False
    other_locks_clear: bool = False
    regular_session: bool = False
    permissions_valid: bool = False
    strategy_reassessed: bool = False
    risk_reassessed: bool = False
    broker_restored: bool = False
    affected_accounts_matched: bool = False
    restarted_and_reported: bool = False
    origin_order_confirmed: bool = False
    backup_verified: bool = False
    reconstruction_verified: bool = False
    storage_restored: bool = False
    reauthenticated: bool = False
    approved_after_verification: bool = False
    training_checkpoint_verified: bool = False


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    requires_approval: bool
    requires_reevaluation: bool
    blockers: tuple[str, ...]
    resume_training: bool
    training_only: bool
    order_allowed: bool = field(default=False, init=False)
    resend_allowed: bool = field(default=False, init=False)

    @property
    def ready(self) -> bool:
        """장애별 재개 점검 통과 여부. 학습 장애만으로 기존 운용 상태를 바꾸지 않는다."""
        return not self.training_only and not self.blockers

    @property
    def discard_pending_signals(self) -> bool:
        return not self.training_only


def assess_recovery(
    faults: set[Fault] | frozenset[Fault], checks: RecoveryChecks,
    *, disconnected_at: datetime | None = None, restored_at: datetime | None = None,
) -> RecoveryDecision:
    if (type(faults) not in (set, frozenset) or not faults
            or any(type(f) is not Fault for f in faults) or type(checks) is not RecoveryChecks):
        raise ValueError("알려진 장애와 복구 점검이 필요합니다.")
    training = Fault.TRAINING in faults and checks.training_checkpoint_verified is True
    if faults == {Fault.TRAINING}:
        return RecoveryDecision(False, False, (), training, True)

    required = [
        "previously_authorized", "authenticated", "quotes_fresh", "orders_matched",
        "fills_matched", "balances_matched", "gaps_restored", "risk_monitored",
        "limits_checked", "other_locks_clear", "regular_session", "permissions_valid",
    ]
    approval = bool(faults & {Fault.CRASH, Fault.UNKNOWN_ORDER, Fault.DATA_CORRUPTION})
    reevaluate = False
    blockers = []
    if Fault.NETWORK in faults:
        start = local_time(disconnected_at) if disconnected_at is not None else None
        end = local_time(restored_at) if restored_at is not None else None
        if end is None:
            blockers.append("network_unconfirmed")
        if start is None or end is None or end - start >= timedelta(minutes=30):
            approval = True
        elif end < start:
            raise ValueError("복구 시각이 단절 감지보다 이릅니다.")
        elif end - start > timedelta(minutes=5):
            reevaluate = True
            required.extend(("strategy_reassessed", "risk_reassessed"))

    if Fault.API in faults:
        required.extend(("broker_restored", "affected_accounts_matched"))
    if Fault.CRASH in faults:
        required.extend(("restarted_and_reported", "backup_verified"))
    if Fault.UNKNOWN_ORDER in faults:
        required.append("origin_order_confirmed")
    if Fault.DATA_CORRUPTION in faults:
        required.extend(("backup_verified", "reconstruction_verified"))
    if Fault.STORAGE in faults:
        required.extend(("storage_restored", "backup_verified"))
    if approval:
        required.extend(("reauthenticated", "approved_after_verification"))
    blockers.extend(k for k in dict.fromkeys(required) if getattr(checks, k) is not True)
    return RecoveryDecision(approval, reevaluate, tuple(blockers), training and not blockers, False)
