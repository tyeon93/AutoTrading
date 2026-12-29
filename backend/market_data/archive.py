"""가상 시세의 버전 이력과 메모리 복구본. 외부 자료와 파일을 읽지 않는다."""

from dataclasses import dataclass, fields
from datetime import UTC, datetime, timezone
from hashlib import sha256
import json
from threading import Lock
from typing import Self


_TIMES = ("observed_at", "published_at", "received_at", "available_at")
_FORMAT = 1


def _timestamp(value: datetime) -> datetime:
    """원래 UTC 오프셋을 고정해 일광절약시간 전환 시의 동일 현지 시각도 구분한다."""
    try:
        if type(value) is datetime and (offset := value.utcoffset()) is not None:
            fixed = value.replace(tzinfo=timezone(offset))
            fixed.astimezone(UTC)  # UTC로 표현할 수 없는 경곗값 제외
            if datetime.fromisoformat(fixed.isoformat()) == fixed:
                return fixed
    except (NotImplementedError, OverflowError, TypeError, ValueError):
        pass
    raise ValueError("시간대가 명확한 확정 시각이 필요합니다.")


@dataclass(frozen=True, slots=True)
class MarketEvent:
    """한 관측의 원본 또는 정정본. value는 가상 자료의 정수 단위 값이다."""

    source: str
    source_id: str
    market: str
    symbol: str
    interval: str
    observed_at: datetime
    published_at: datetime
    received_at: datetime
    available_at: datetime
    version: int
    value: int
    sequence: int | None = None
    adjusted: bool = False

    def __post_init__(self) -> None:
        for name in (self.source, self.source_id, self.market, self.symbol, self.interval):
            if type(name) is not str or not name or not name.isprintable() or " " in name:
                raise ValueError("출처와 상품·자료 식별자가 필요합니다.")
        if type(self.version) is not int or self.version < 1 or type(self.value) is not int:
            raise ValueError("양의 정수 버전과 정수 값이 필요합니다.")
        if type(self.adjusted) is not bool:
            raise ValueError("수정 여부를 확인하세요.")
        if self.sequence is not None or self.interval.casefold() == "tick":
            if type(self.sequence) is not int or self.sequence < 0:
                raise ValueError("체결 순번은 0 이상의 정수여야 합니다.")
        # 복구본으로 직렬화할 수 없는 값 한 건이 전체 백업을 막지 않도록 한다.
        try:
            for number in (self.version, self.value, self.sequence):
                str(number)
        except ValueError:
            raise ValueError("복구본에 기록할 수 있는 정수 자릿수를 초과했습니다.") from None
        for field in _TIMES:
            object.__setattr__(self, field, _timestamp(getattr(self, field)))
        if not self.observed_at <= self.published_at <= self.received_at <= self.available_at:
            raise ValueError("관측·발표·수신·사용 가능 시각 순서를 확인하세요.")

    def _key(self) -> tuple:
        return (
            self.observed_at, self.market, self.symbol, self.interval, self.adjusted,
            self.sequence if self.sequence is not None else -1, self.source,
        )


class MarketArchive:
    """공급원별 관측 이력을 보존하고 판단 시점에 알려진 최고 버전만 반환한다."""

    def __init__(self) -> None:
        self._history: dict[tuple, dict[int, MarketEvent]] = {}
        self._originals: dict[tuple, tuple] = {}
        self._lock = Lock()

    def collect(self, event: MarketEvent) -> bool:
        """재수집은 최초 수신·사용 가능 시각을 유지한다. 값 변경에는 새 버전이 필요하다."""
        if type(event) is not MarketEvent:
            raise TypeError("가상 시장 자료가 필요합니다.")
        key = event._key()
        original = (event.source, event.source_id, event.adjusted, event.sequence)
        with self._lock:
            if self._originals.get(original, key) != key:
                raise ValueError("원본 식별자가 다른 관측에 사용되었습니다.")
            versions = self._history.setdefault(key, {})
            previous = versions.get(event.version)
            if previous is not None:
                if (
                    previous.source_id != event.source_id
                    or previous.published_at != event.published_at
                    or previous.value != event.value
                ):
                    raise ValueError("같은 관측 버전의 원본이 일치하지 않습니다.")
                return False
            versions[event.version] = event
            self._originals[original] = key
            return True

    def replay(self, as_of: datetime) -> tuple[MarketEvent, ...]:
        cutoff = _timestamp(as_of)
        result = []
        with self._lock:
            for key in sorted(self._history):
                versions = self._history[key]
                visible = (v for v, event in versions.items() if event.available_at <= cutoff)
                version = max(visible, default=None)
                if version is not None:
                    result.append(versions[version])
        return tuple(result)

    def backup(self) -> bytes:
        """이력 전체를 정렬해 저장한다. 체크섬은 로컬 손상 검사용이며 서명이 아니다."""
        with self._lock:
            events = [
                versions[version]
                for _, versions in sorted(self._history.items())
                for version in sorted(versions)
            ]
        rows = []
        for event in events:
            row = {field.name: getattr(event, field.name) for field in fields(MarketEvent)}
            for name in _TIMES:
                row[name] = row[name].isoformat()
            rows.append(row)
        payload = json.dumps([_FORMAT, rows], separators=(",", ":")).encode()
        return sha256(payload).digest() + payload

    @classmethod
    def restore(cls, blob: bytes) -> Self:
        """별도 인스턴스에 모두 재구성한 뒤 원본과 일치할 때만 반환한다."""
        try:
            if type(blob) is not bytes or sha256(blob[32:]).digest() != blob[:32]:
                raise ValueError
            version, rows = json.loads(blob[32:])
            if version != _FORMAT or type(rows) is not list:
                raise ValueError
            restored = cls()
            for row in rows:
                for name in _TIMES:
                    row[name] = datetime.fromisoformat(row[name])
                if not restored.collect(MarketEvent(**row)):
                    raise ValueError
            if restored.backup() != blob:
                raise ValueError
            return restored
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise ValueError("시장 자료 복구본이 손상되었거나 지원하지 않는 형식입니다.") from None
