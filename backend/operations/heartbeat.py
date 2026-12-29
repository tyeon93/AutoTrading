"""가상 독립 감시기. 미응답 시각과 주의·긴급 구분만 반환한다."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from .decisions import local_time


@dataclass(frozen=True, slots=True)
class SilenceAlert:
    level: Literal["warning", "urgent"]
    silent_since: datetime
    last_received: datetime | None


class HeartbeatMonitor:
    """한 가동 예정 구간을 감시한다. 예약이 없으면 휴식한다."""

    interval = timedelta(minutes=5)

    def __init__(self, scheduled_at: datetime | None):
        self._scheduled = None if scheduled_at is None else local_time(scheduled_at)
        self._last_event = self._last_received = None
        self._level = 0

    def _advance(self, at: datetime) -> datetime:
        current = local_time(at)
        if self._last_event is not None and current < self._last_event:
            raise ValueError("신호와 점검 시각이 역전됐습니다.")
        self._last_event = current
        return current

    def receive(self, at: datetime) -> None:
        current = self._advance(at)
        if self._scheduled is not None and current >= self._scheduled:
            self._last_received = current
            self._level = 0

    def stop(self) -> None:
        self._scheduled = None

    def check(self, at: datetime) -> SilenceAlert | None:
        current = self._advance(at)
        if self._scheduled is None:
            return None
        start = self._last_received or self._scheduled
        elapsed = current - start
        # 점검이 지연되면 이미 지난 단계까지 몰아서 되풀이하지 않는다.
        level = 2 if elapsed >= 3 * self.interval else 1 if elapsed >= 2 * self.interval else 0
        if level <= self._level:
            return None
        self._level = level
        return SilenceAlert("urgent" if level == 2 else "warning", start, self._last_received)
