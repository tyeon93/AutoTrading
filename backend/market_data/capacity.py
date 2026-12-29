"""가상 드라이브 하나의 프로그램 점유량과 아직 기록하지 않은 예약량을 분리한다."""

from threading import Lock


def _check_id(value: str) -> None:
    if type(value) is not str or not value.strip() or not value.isprintable():
        raise ValueError("드라이브와 작업의 식별자가 필요합니다.")


def _check_bytes(value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError("용량은 0 이상의 정수 바이트여야 합니다.")


class DriveBudget:
    """같은 드라이브를 쓰는 모든 작업이 공유하는 프로세스 내 예약 장부.

    used_bytes는 프로그램 점유량 전체, free_bytes는 실제 남은 디스크 용량이다.
    측정 불가는 None으로 받고 필수 기록 여유분은 작업에 배정하지 않는다.
    """

    def __init__(
        self,
        drive_id: str,
        total_bytes: int | None,
        used_bytes: int | None,
        free_bytes: int | None,
        safety_bytes: int = 0,
    ) -> None:
        _check_id(drive_id)
        _check_bytes(safety_bytes)
        self._drive_id = drive_id
        self._safety = safety_bytes
        self._jobs: dict[str, tuple[int, int]] = {}
        self._lock = Lock()
        self.measure(total_bytes, used_bytes, free_bytes)

    @property
    def drive_id(self) -> str:
        return self._drive_id

    def measure(
        self, total_bytes: int | None, used_bytes: int | None, free_bytes: int | None
    ) -> None:
        """기동·작업 전의 새 가상 측정치로 갱신한다. 미기록 예약은 그대로 둔다."""
        with self._lock:
            self._limit = self._used = self._free = None
            for value in (total_bytes, used_bytes, free_bytes):
                if value is not None:
                    _check_bytes(value)
            if total_bytes is not None:
                if (used_bytes or 0) + (free_bytes or 0) > total_bytes:
                    raise ValueError("드라이브 전체 용량과 측정값이 일치하지 않습니다.")
                self._limit = total_bytes // 2
            self._used = used_bytes
            self._free = free_bytes

    @property
    def limit_bytes(self) -> int | None:
        with self._lock:
            return self._limit

    def _remaining(self) -> int | None:
        if self._limit is None or self._used is None or self._free is None:
            return None
        reserved = sum(size + temp for size, temp in self._jobs.values())
        return min(self._limit - self._used, self._free) - self._safety - reserved

    @property
    def available_bytes(self) -> int | None:
        with self._lock:
            remaining = self._remaining()
            return None if remaining is None else max(0, remaining)

    @property
    def status(self) -> str:
        """실제 한도 도달과 디스크 부족, 미확인, 예약 소진을 구분한다."""
        with self._lock:
            if self._limit is not None and self._used is not None and self._used >= self._limit:
                return "program_limit"
            if self._free is not None and self._free <= self._safety:
                return "disk_space"
            remaining = self._remaining()
            if remaining is None:
                return "unknown"
            return "reserved" if remaining <= 0 else "available"

    def reserve(self, job_id: str, size_bytes: int, *, temporary_bytes: int = 0) -> bool:
        """최종 증가분과 작업 중 임시 사본의 동시 최대치를 원자적으로 예약한다."""
        _check_id(job_id)
        _check_bytes(size_bytes)
        _check_bytes(temporary_bytes)
        peak = size_bytes + temporary_bytes
        if peak == 0:
            raise ValueError("예약할 용량이 필요합니다.")
        with self._lock:
            remaining = self._remaining()
            if job_id in self._jobs or remaining is None or peak > remaining:
                return False
            self._jobs[job_id] = (size_bytes, temporary_bytes)
            return True

    def release(self, job_id: str) -> None:
        _check_id(job_id)
        with self._lock:
            if self._jobs.pop(job_id, None) is None:
                raise ValueError("미기록 예약이 없습니다.")

    def commit(self, job_id: str, actual_bytes: int) -> None:
        """미기록 예약을 실제 증가분으로 전환하고 임시분과 잔여분을 반환한다."""
        _check_id(job_id)
        _check_bytes(actual_bytes)
        with self._lock:
            if job_id not in self._jobs or actual_bytes > self._jobs[job_id][0]:
                raise ValueError("최종 증가분의 예약을 확인하세요.")
            remaining = self._remaining()
            if remaining is None or remaining < 0:
                raise ValueError("예약 작업의 용량을 다시 확인하세요.")
            self._used += actual_bytes
            self._free -= actual_bytes
            del self._jobs[job_id]
