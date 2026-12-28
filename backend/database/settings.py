"""kr-stock-lab-1의 가상 입력을 검증하고 불변 계획 정보로 변환한다."""

import re
from collections import defaultdict
from datetime import date
from typing import NamedTuple
from unicodedata import category

from backend.contracts import AccountScope


VERSION = "kr-stock-lab-1"
# web/policy.ts의 당시 순서다. 이후 화면 변경과 무관하게 유지한다.
_BROKERS = ("kis", "nh", "kb", "shinhan")
_MODES = {"실전": "live", "모의": "paper"}
_WIDTHS = (2, 2, 3, 3, 2, 3, 3, 3, 6, 6, 7)
_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,14}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
_HISTORY = re.compile(r"(\d{4}-\d\d-\d\d) 변경 · (미확인|\d{4}-\d\d-\d\d) → (미확인|\d{4}-\d\d-\d\d)")


class Schedule(NamedTuple):
    id: str
    environment: str
    broker_id: str
    name: str
    date: str
    history: tuple[str, ...]


class Plan(NamedTuple):
    scope: AccountScope
    name: str
    amount: int
    requested_schedule_id: str
    pending_reason: str | None

    @property
    def schedule_id(self) -> str | None:
        return self.requested_schedule_id if self.pending_reason is None else None


class Settings(NamedTuple):
    accounts: tuple[Plan, ...]
    schedules: tuple[Schedule, ...]
    ratios: tuple[tuple[int | float, ...], ...]
    capital: int
    days: int

    @property
    def pending(self) -> tuple[Plan, ...]:
        return tuple(a for a in self.accounts if a.pending_reason is not None)


def check_id(value: str) -> None:
    if type(value) is not str or not _ID.fullmatch(value):
        raise ValueError("가상 내부 ID가 필요합니다.")


def _integer(value, minimum=0, maximum=10**12):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("설정 정수 범위가 올바르지 않습니다.")
    return value


def _fields(obj, fields):
    if type(obj) is not dict or obj.keys() != set(fields.split()):
        raise ValueError("관리센터 설정 필드가 일치하지 않습니다.")


def _valid_alias(name):
    if type(name) is not str or not 1 <= len(name) <= 24 or name != name.strip():
        return False
    # 내부 공백과 이모지 결합자(ZWJ)는 보존한다. 고립 서로게이트는 인코딩 전에 거부한다.
    visible = name.replace("\u200d", "")
    if not visible.strip() or any(category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in visible):
        return False
    # 브라우저의 maxLength는 UTF-16 코드 단위 수를 센다.
    return len(name.encode("utf-16-le")) <= 48 and not re.search(r"[0-9]{5}|[a-zA-Z0-9_-]{16}", name)


def _connection(row):
    check_id(row["id"])
    name, mode = row["name"], row["mode"]
    if not _valid_alias(name):
        raise ValueError("관리센터 별칭이 올바르지 않습니다.")
    if type(mode) is not str or mode not in _MODES:
        raise ValueError("알 수 없는 설정 환경입니다.")
    return _MODES[mode], _BROKERS[_integer(row["b"], 0, 3)]


def _date(value):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("일정 날짜 형식이 올바르지 않습니다.") from None
    if parsed.isoformat() != value or not 2000 <= parsed.year <= 2199:
        raise ValueError("일정 날짜 범위가 올바르지 않습니다.")


def _schedule(row):
    _fields(row, "id b mode name date history")
    environment, broker = _connection(row)
    if row["date"] != "":
        _date(row["date"])
    if type(row["history"]) is not list:
        raise ValueError("이력 목록이 필요합니다.")
    for entry in row["history"]:
        match = _HISTORY.fullmatch(entry) if type(entry) is str else None
        if not match:
            raise ValueError("일정 변경 이력이 올바르지 않습니다.")
        for value in match.groups():
            if value != "미확인":
                _date(value)
    return Schedule(row["id"], environment, broker, row["name"], row["date"], tuple(row["history"]))


def _ratios(rows):
    if type(rows) is not list or len(rows) != len(_WIDTHS):
        raise ValueError("비율 행 수가 일치하지 않습니다.")
    for i, (row, width) in enumerate(zip(rows, _WIDTHS)):
        if type(row) is not list or len(row) != width:
            raise ValueError("비율 열 수가 일치하지 않습니다.")
        if any(type(x) not in (int, float) or not 0 <= x <= 100 for x in row):
            raise ValueError("비율 범위가 올바르지 않습니다.")
        if i == 4 and min(row) <= 0:
            raise ValueError("낙폭 한도는 양수여야 합니다.")
        if (i < 4 or i >= 8) and abs(sum(row) - 100) >= 1e-7:
            raise ValueError("합계형 비율은 100이어야 합니다.")
    return tuple(map(tuple, rows))


def parse_settings(data: dict) -> Settings:
    _fields(data, "accounts keys ratios capital days")
    if type(data["accounts"]) is not list or type(data["keys"]) is not list:
        raise ValueError("계좌와 만료 일정 목록이 필요합니다.")
    schedules = tuple(map(_schedule, data["keys"]))
    by_id = defaultdict(list)
    alias_ids = {}
    for schedule in schedules:
        alias = (schedule.environment, schedule.broker_id, schedule.name)
        if alias_ids.setdefault(alias, schedule.id) != schedule.id:
            raise ValueError("같은 환경과 증권사에서 만료 일정 별칭이 중복되었습니다.")
        by_id[schedule.id].append(schedule)

    plans = []
    for row in data["accounts"]:
        _fields(row, "id b mode name key amount")
        environment, broker = _connection(row)
        scope = AccountScope(environment, broker, row["id"])
        key = row["key"]
        if key != "":
            check_id(key)
        matches = by_id[key]
        if not key:
            reason = "unlinked"
        elif not matches:
            reason = "missing"
        elif len(matches) > 1:
            reason = "ambiguous"
        elif (matches[0].environment, matches[0].broker_id) != (environment, broker):
            reason = "scope_mismatch"
        else:
            reason = None
        plans.append(Plan(scope, row["name"], _integer(row["amount"]), key, reason))
    return Settings(tuple(plans), schedules, _ratios(data["ratios"]),
                    _integer(data["capital"], 1), _integer(data["days"], 1, 365))
