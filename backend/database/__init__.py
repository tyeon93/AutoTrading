"""외부 파일이나 실제 브라우저를 읽지 않는 DB-001 가상 설정 저장소."""

import json
import sqlite3
from dataclasses import astuple

from backend.contracts import AccountScope
from .settings import VERSION, Plan, Schedule, Settings, check_id, parse_settings

__all__ = ("SettingsStore", "Plan", "Schedule", "Settings")

_SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE imports (
    source TEXT NOT NULL, version TEXT NOT NULL, capital INTEGER NOT NULL,
    days INTEGER NOT NULL, ratios TEXT NOT NULL, schedules TEXT NOT NULL,
    PRIMARY KEY (source, version)
);
CREATE TABLE plans (
    source TEXT NOT NULL, version TEXT NOT NULL, position INTEGER NOT NULL,
    environment TEXT NOT NULL, broker TEXT NOT NULL, account TEXT NOT NULL,
    name TEXT NOT NULL, amount INTEGER NOT NULL, requested_id TEXT NOT NULL, reason TEXT,
    FOREIGN KEY (source, version) REFERENCES imports,
    PRIMARY KEY (environment, broker, account),
    UNIQUE (environment, broker, name)
);
CREATE TABLE verified_refs (
    environment TEXT NOT NULL, broker TEXT NOT NULL, account TEXT NOT NULL,
    product TEXT NOT NULL, reference TEXT NOT NULL,
    FOREIGN KEY (environment, broker, account) REFERENCES plans,
    PRIMARY KEY (environment, broker, account, product),
    UNIQUE (environment, broker, product, reference)
);
"""


class SettingsStore:
    """각 인스턴스는 독립된 메모리 DB다. 원본 ID와 이전 버전별로 한 번만 저장한다."""

    def __init__(self):
        self._db = sqlite3.connect(":memory:")
        self._db.executescript(_SCHEMA)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._db.close()

    def copy(self) -> "SettingsStore":
        """복원 시험용으로 현재 상태를 다른 메모리 DB에 복제한다."""
        target = SettingsStore()
        self._db.backup(target._db)
        return target

    def load(self, source_id: str) -> Settings | None:
        check_id(source_id)
        key = (source_id, VERSION)
        result = self._db.execute(
            "SELECT capital, days, ratios, schedules FROM imports WHERE source=? AND version=?",
            key,
        ).fetchone()
        if result is None:
            return None
        capital, days, ratios, schedules = result
        rows = self._db.execute(
            """SELECT environment, broker, account, name, amount, requested_id, reason
               FROM plans WHERE source=? AND version=? ORDER BY position""", key
        )
        return Settings(
            tuple(Plan(AccountScope(*row[:3]), *row[3:]) for row in rows),
            tuple(Schedule(*row[:5], tuple(row[5])) for row in json.loads(schedules)),
            tuple(map(tuple, json.loads(ratios))),
            capital, days,
        )

    def migrate(self, source_id: str, data: dict) -> Settings:
        """검증한 가상 Data 사본을 이전한다. 다른 내용으로 재사용한 원본 ID는 거부한다."""
        check_id(source_id)
        expected = parse_settings(data)
        current = self.load(source_id)
        if current is not None:
            if current != expected:
                raise ValueError("같은 원본 ID와 이전 버전에 다른 설정이 있습니다.")
            return current
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO imports VALUES (?, ?, ?, ?, ?, ?)",
                    (source_id, VERSION, expected.capital, expected.days,
                     json.dumps(expected.ratios), json.dumps(expected.schedules)),
                )
                for i, plan in enumerate(expected.accounts):
                    self._db.execute(
                        "INSERT INTO plans VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (source_id, VERSION, i, *astuple(plan.scope), *plan[1:]),
                    )
                # 계좌·일정의 연결과 보류 사유, 금액, 순서, 비율까지 행 단위로 대조한다.
                stored = self.load(source_id)
                if stored != expected:
                    raise ValueError("이전 결과 대조에 실패했습니다.")
                return stored
        except sqlite3.IntegrityError:
            raise ValueError("계좌 범위나 별칭이 중복되었습니다.") from None

    def register_reference(self, scope: AccountScope, product: str, reference: str) -> None:
        """별도로 검증된 가상 식별 참조만 등록한다. 일정이나 별칭으로 추정하지 않는다."""
        if type(scope) is not AccountScope:
            raise TypeError("계좌 범위가 필요합니다.")
        check_id(product)
        check_id(reference)
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO verified_refs VALUES (?, ?, ?, ?, ?)",
                    (*astuple(scope), product, reference),
                )
        except sqlite3.IntegrityError:
            raise ValueError("등록되지 않은 계좌이거나 식별 참조가 중복되었습니다.") from None
