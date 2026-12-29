"""단일 작성자용 가상 비상 로그. 작업 내용이나 외부 응답 대신 정해진 코드만 쓴다."""

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from uuid import uuid4

from .decisions import Extension, Fault, ShutdownChecks, ShutdownDecision, Task, assess_shutdown, local_time


class Stage(Enum):
    STARTED = "started"
    CHECKPOINT = "checkpoint"
    COMPLETED = "completed"
    FAILED = "failed"
    RECOVERED = "recovered"


def _validate_transition(previous: Stage | None, stage: Stage) -> None:
    if previous is None:
        valid = stage is Stage.STARTED
    elif previous is Stage.FAILED:
        valid = stage is Stage.RECOVERED
    else:
        valid = stage in (Stage.CHECKPOINT, Stage.COMPLETED, Stage.FAILED)
    if not valid:
        raise ValueError("작업 시작·진행·실패·복구 순서를 확인하세요.")


@dataclass(frozen=True, slots=True)
class RunReport:
    run_id: str
    last_saved_at: datetime | None
    completed: tuple[Task, ...]
    in_progress: tuple[Task, ...]
    last_checkpoint: Task | None
    last_fault: Fault | None
    damaged: bool
    recovered_and_confirmed: bool

    @property
    def unknown_since(self) -> datetime | None:
        """마지막 정상 기록 이후는 결과 미확인. 첫 줄부터 손상이면 구간 시작도 모른다."""
        return self.last_saved_at


def _directory(root: Path) -> Path:
    # 실사용 경로와 분리하고 동기화 폴더·공유 경로에는 쓰지 않는다.
    if str(root).startswith(("//", "\\\\")):
        raise ValueError("로컬 임시 경로가 필요합니다.")
    temp = Path(tempfile.gettempdir()).resolve()
    resolved = Path(root).resolve(strict=True)
    if (resolved == temp or not resolved.is_relative_to(temp)
            or any(p.casefold().startswith("onedrive") for p in resolved.parts)):
        raise ValueError("동기화되지 않는 임시 하위 폴더가 필요합니다.")
    directory = resolved / "ops-emergency"
    if directory.resolve() != directory:
        raise ValueError("연결된 경로를 사용할 수 없습니다.")
    return directory


def _files(directory: Path) -> dict[str, list[Path]]:
    groups: dict[str, list[Path]] = {}
    for path in sorted(directory.glob("*.jsonl")):
        match = re.fullmatch(r"([0-9a-f]{32})-[0-9]{8}\.jsonl", path.name)
        if match and path.is_file() and path.resolve() == path:
            groups.setdefault(match[1], []).append(path)
    return groups


def _store(path: Path, payload: bytes, *, append: bool = False) -> None:
    if path.resolve() != path or (append and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("로그 연결 경로를 사용할 수 없습니다.")
    with path.open("ab" if append else "xb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def _fingerprint(paths: list[Path]) -> bytes:
    """확인 이후 추가되거나 변경된 실행을 정리하지 않도록 확인 대상을 고정한다."""
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode("ascii"))
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(65536), b""):
                digest.update(block)
    return digest.hexdigest().encode("ascii")


def _confirmed(marker: Path, paths: list[Path]) -> bool:
    return (marker.is_file() and marker.resolve() == marker
            and marker.read_bytes() == _fingerprint(paths))


def _save_marker(marker: Path, paths: list[Path]) -> None:
    # 저장이 실패하면 파일에 쓴 바이트가 읽히더라도 확정된 표시로 간주하지 않는다.
    temp = marker.with_name(f"{uuid4().hex}.pending")
    try:
        _store(temp, _fingerprint(paths))
        temp.replace(marker)
    finally:
        temp.unlink(missing_ok=True)


def _read(run_id: str, paths: list[Path]) -> tuple[RunReport, int, bool]:
    completed, pending = [], {}
    checkpoint = fault = last = None
    count = 0
    damaged = False
    try:
        for path in paths:
            with path.open("rb") as stream:
                if not stream.peek(1):
                    raise ValueError
                for line in stream:
                    row = json.loads(line)
                    if type(row) is not list or not line.endswith(b"\n"):
                        raise ValueError
                    identity, seq, timestamp, task, stage, reason = row
                    at = local_time(datetime.fromisoformat(timestamp))
                    if (identity != run_id or type(seq) is not int or seq != count + 1
                            or path.name != f"{run_id}-{at:%Y%m%d}.jsonl"
                            or (last is not None and at < last)):
                        raise ValueError
                    if count == 0:
                        if task is not None or reason is not None or stage != "opened":
                            raise ValueError
                    else:
                        task, stage = Task(task), Stage(stage)
                        if (stage is Stage.FAILED) != (reason is not None):
                            raise ValueError
                        _validate_transition(pending.get(task), stage)
                        if stage is Stage.FAILED:
                            fault = Fault(reason)
                        elif stage is Stage.CHECKPOINT:
                            checkpoint = task
                        if stage in (Stage.COMPLETED, Stage.RECOVERED):
                            pending.pop(task, None)
                            completed.append(task)
                        else:
                            pending[task] = stage
                    last, count = at, seq
    except (ValueError, TypeError, OverflowError, RecursionError):
        # 손상 이후 줄도 연속성을 보장할 수 없다.
        damaged = True
    marker = paths[0].with_name(f"{run_id}.confirmed")
    report = RunReport(run_id, last, tuple(completed), tuple(pending), checkpoint, fault,
                       damaged, _confirmed(marker, paths))
    return report, count, not damaged and _confirmed(marker.with_suffix(".closed"), paths)


class EmergencyLog:
    """하나의 가동 구간. 비정상 종료는 close 호출 없이 다음 실행으로 모의한다."""

    def __init__(self, root: Path, now: datetime):
        self._start = self._last = local_time(now)
        self._directory = _directory(root)
        self._directory.mkdir(exist_ok=True)
        self._run_id = uuid4().hex
        self._seq = 0
        self._sealed = False
        self._pending: dict[Task, Stage] = {}
        self._write(self._start, None, "opened", None)

    @property
    def run_id(self) -> str:
        return self._run_id

    @staticmethod
    def reports(root: Path) -> tuple[RunReport, ...]:
        runs = _files(_directory(root))
        return tuple(report for key, files in runs.items()
                     for report, _, closed in [_read(key, files)] if not closed)

    def _write(self, now: datetime, task: Task | None, stage: str, reason: Fault | None) -> None:
        at = local_time(now)
        if self._sealed or at < self._last:
            raise ValueError("종료된 실행이나 과거 시각에는 기록할 수 없습니다.")
        path = self._directory / f"{self.run_id}-{at:%Y%m%d}.jsonl"
        row = [self.run_id, self._seq + 1, at.isoformat(), task.value if task else None,
               stage, reason.value if reason else None]
        payload = (json.dumps(row, separators=(",", ":")) + "\n").encode("ascii")
        try:
            _store(path, payload, append=self._seq > 0 and at.date() == self._last.date())
        except (OSError, ValueError):
            self._sealed = True
            raise
        self._last = at
        self._seq += 1

    def record(self, now: datetime, task: Task, stage: Stage, *, reason: Fault | None = None) -> None:
        if type(task) is not Task or type(stage) is not Stage:
            raise ValueError("등록된 작업과 단계만 기록할 수 있습니다.")
        if (stage is Stage.FAILED and type(reason) is not Fault
                or stage is not Stage.FAILED and reason is not None):
            raise ValueError("실패 시에만 등록된 장애 사유가 필요합니다.")
        _validate_transition(self._pending.get(task), stage)
        self._write(now, task, stage.value, reason)
        if stage in (Stage.COMPLETED, Stage.RECOVERED):
            self._pending.pop(task)
        else:
            self._pending[task] = stage

    def mark_recovered(self, run_id: str, *, recovery_verified: bool, user_confirmed: bool) -> bool:
        """기존 실행의 복구 완료와 사용자 확인을 함께 기록한다. 재개 승인은 별도다."""
        if (self._sealed or type(run_id) is not str or run_id == self.run_id or recovery_verified is not True
                or user_confirmed is not True):
            return False
        paths = _files(self._directory).get(run_id)
        if not paths:
            return False
        marker = self._directory / f"{run_id}.confirmed"
        if not _confirmed(marker, paths):
            _save_marker(marker, paths)
        return True

    def close(self, now: datetime, checks: ShutdownChecks,
              *, extensions: Mapping[int, Extension] | None = None) -> ShutdownDecision:
        result = assess_shutdown(self._start, now, checks, extensions=extensions)
        if not result.can_shutdown:
            return result
        if any(not (task in (Task.TRAINING, Task.BACKTEST) and stage is Stage.CHECKPOINT
                    and result.stop_research) for task, stage in self._pending.items()):
            return replace(result, blockers=("pending_tasks",))
        paths = _files(self._directory).get(self.run_id)
        if not paths or self._sealed:
            raise ValueError("현재 실행 기록이 일치하지 않아 정상 종료를 보류합니다.")
        report, count, closed = _read(self.run_id, paths)
        if (closed or count != self._seq or report.damaged
                or report.in_progress != tuple(self._pending)):
            raise ValueError("현재 실행 기록 손상으로 정상 종료를 보류합니다.")
        if local_time(now) < self._last:
            raise ValueError("마지막 기록보다 이른 시각에 종료할 수 없습니다.")
        _save_marker(self._directory / f"{self.run_id}.closed", paths)
        self._sealed = True
        for key, paths in _files(self._directory).items():
            marker = self._directory / f"{key}.closed"
            if not _confirmed(marker, paths):
                marker = marker.with_suffix(".confirmed")
            if _confirmed(marker, paths):
                for path in paths:
                    path.unlink()
                marker.unlink()
        return result
