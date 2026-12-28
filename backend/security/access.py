"""SEC-001. 호출자가 제공한 가상 상태와 시각만 사용한다."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4

from backend.contracts import AccountScope


def _utc(value: datetime) -> datetime:
    if type(value) is datetime:
        try:
            offset = value.utcoffset()
            if offset is not None:
                return value.replace(tzinfo=timezone.utc) - offset
        except (NotImplementedError, OverflowError, TypeError, ValueError):
            pass
    raise ValueError("시간대가 확인되는 시각이 필요합니다.")


def _supported(scope: AccountScope) -> bool:
    return (
        type(scope) is AccountScope
        and scope.environment in ("paper", "live")
        and scope.broker_id in ("kis", "nh")
    )


@dataclass(frozen=True, slots=True, repr=False)
class CredentialRef:
    """한 계좌의 가상 인증 상태. 참조 ID는 직접 생성하며 비밀 원문을 받지 않는다."""

    scope: AccountScope
    expires_at: datetime | None
    status: Literal["unknown", "active", "revoked"] = "unknown"
    read_allowed: bool = False
    ref_id: UUID = field(default_factory=uuid4, init=False)

    def __post_init__(self) -> None:
        if not _supported(self.scope):
            raise ValueError("가상 조회 대상 범위가 아닙니다.")
        if type(self.status) is not str or self.status not in ("unknown", "active", "revoked"):
            raise ValueError("유효한 인증 상태가 필요합니다.")
        if type(self.read_allowed) is not bool:
            raise TypeError("조회 권한은 참 또는 거짓이어야 합니다.")
        if self.expires_at is not None:
            object.__setattr__(self, "expires_at", _utc(self.expires_at))


def is_allowed(
    ref: CredentialRef | None, scope: AccountScope, action: str, *, now: datetime
) -> bool:
    """최신 가상 인증 상태로 잔고 조회만 판정한다. 승인 이력을 권한으로 쓰지 않는다."""
    if type(action) is not str or action != "read":
        return False
    if type(ref) is not CredentialRef or not _supported(scope) or ref.scope != scope:
        return False
    if ref.status != "active" or not ref.read_allowed or ref.expires_at is None:
        return False
    try:
        return _utc(now) < ref.expires_at
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class Decision:
    """recorded는 이번 호출로 유효한 승인 또는 거절을 처음 기록했을 때만 참이다."""

    status: Literal["approved", "rejected", "invalidated"]
    recorded: bool
    decided_at: datetime
    reason: str | None = None


@dataclass(slots=True, repr=False)
class _Request:
    scope: AccountScope
    policy_version: int
    opened_at: datetime
    expires_at: datetime
    result: Decision | None = None


class ApprovalBook:
    """한 프로세스 안의 가상 검토 요청만 다룬다. 재시작하면 이전 ID는 인식하지 않는다."""

    def __init__(self) -> None:
        self._requests: dict[UUID, _Request] = {}
        self._lock = Lock()

    def open(
        self, scope: AccountScope, *, policy_version: int, expires_at: datetime, now: datetime
    ) -> UUID:
        if not _supported(scope) or type(policy_version) is not int or policy_version < 1:
            raise ValueError("유효한 계좌 범위와 정책 버전이 필요합니다.")
        start, end = _utc(now), _utc(expires_at)
        if start >= end:
            raise ValueError("만료된 요청은 만들 수 없습니다.")
        with self._lock:
            request_id = uuid4()
            self._requests[request_id] = _Request(scope, policy_version, start, end)
            return request_id

    def decide(
        self,
        request_id: UUID,
        choice: Literal["approve", "reject"],
        *,
        scope: AccountScope,
        policy_version: int,
        now: datetime,
        authenticated: bool,
        connected: bool,
        conditions_met: bool,
    ) -> Decision:
        """현재 상태는 신뢰된 가상 입력이다. 변경된 조건과 단절은 새 요청을 요구한다."""
        if authenticated is not True or type(request_id) is not UUID or not _supported(scope):
            raise PermissionError("검토 권한을 확인할 수 없습니다.")
        if type(choice) is not str or choice not in ("approve", "reject"):
            raise ValueError("명시적인 승인 또는 거절이 필요합니다.")
        at = _utc(now)
        with self._lock:
            request = self._requests.get(request_id)
            if request is None or request.scope != scope:
                raise PermissionError("검토 요청을 확인할 수 없습니다.")
            same_policy = type(policy_version) is int and policy_version == request.policy_version
            if request.result is not None:
                if not same_policy or connected is not True:
                    raise PermissionError("기존 결과의 조회 조건이 일치하지 않습니다.")
                result = request.result
                return Decision(result.status, False, result.decided_at, result.reason)

            reason = None
            if connected is not True:
                reason = "disconnected"
            elif not request.opened_at <= at < request.expires_at:
                reason = "outside_window"
            elif not same_policy:
                reason = "policy_changed"
            elif conditions_met is not True:
                reason = "conditions_changed"

            if reason is not None:
                request.result = Decision("invalidated", False, at, reason)
            else:
                status = "approved" if choice == "approve" else "rejected"
                request.result = Decision(status, True, at)
            return request.result
