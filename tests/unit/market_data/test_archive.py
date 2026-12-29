"""T04 · 자료를 수집한 순서와 사용 가능 시각을 구분한다."""

import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256

from backend.market_data import MarketArchive, MarketEvent


AT = datetime(2026, 12, 28, 9, tzinfo=timezone(timedelta(hours=9)))
MINUTE = timedelta(minutes=1)
TICK = MarketEvent("demo", "event1", "KRX", "ABC", "tick", AT, AT, AT, AT, 1, 100, 0)
CORRECTION = replace(
    TICK, version=2, value=110, published_at=AT + MINUTE,
    received_at=AT + 2 * MINUTE, available_at=AT + 3 * MINUTE,
)


class MarketArchiveTests(unittest.TestCase):
    def setUp(self):
        self.archive = MarketArchive()

    def test_replay_uses_latest_visible_version_even_if_received_out_of_order(self):
        self.archive.collect(CORRECTION)
        self.archive.collect(TICK)
        self.assertEqual(self.archive.replay(AT - timedelta(microseconds=1)), ())
        for at in (AT, CORRECTION.published_at, CORRECTION.received_at,
                   CORRECTION.available_at - timedelta(microseconds=1)):
            self.assertEqual(self.archive.replay(at), (TICK,))
        self.assertEqual(self.archive.replay(CORRECTION.available_at), (CORRECTION,))
        self.assertEqual(self.archive.replay(AT), (TICK,))

    def test_overseas_release_is_compared_by_instant_and_offset_survives_restore(self):
        local = AT.astimezone(timezone(timedelta(hours=-5)))
        foreign = replace(TICK, market="demo-us", observed_at=local, published_at=local,
                          available_at=AT + MINUTE)
        self.archive.collect(foreign)
        copied = MarketArchive.restore(self.archive.backup())
        self.assertEqual(copied.replay(AT), ())
        event, = copied.replay((AT + MINUTE).astimezone(UTC))
        self.assertEqual(event.observed_at.isoformat(), local.isoformat())
        self.assertEqual(event.received_at.isoformat(), AT.isoformat())

    def test_duplicates_do_not_change_first_known_time(self):
        self.archive.collect(CORRECTION)
        for delay in (MINUTE, 5 * MINUTE):
            duplicate = replace(CORRECTION, received_at=AT + delay, available_at=AT + delay)
            self.assertFalse(self.archive.collect(duplicate))
        self.assertEqual(self.archive.replay(CORRECTION.received_at), ())
        self.assertEqual(self.archive.replay(CORRECTION.available_at), (CORRECTION,))

    def test_conflicts_leave_verified_record_unchanged(self):
        self.archive.collect(TICK)
        before = self.archive.backup()
        for change in (dict(value=101), dict(symbol="XYZ"), dict(source_id="event2"),
                       dict(published_at=AT + MINUTE, received_at=AT + MINUTE,
                            available_at=AT + MINUTE)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.archive.collect(replace(TICK, **change))
            self.assertEqual(self.archive.backup(), before)

    def test_distinct_ticks_adjustments_sources_and_bars_are_retained(self):
        events = (TICK, replace(TICK, sequence=1), replace(TICK, adjusted=True),
                  replace(TICK, source="other"), replace(TICK, source_id="bar",
                                                          interval="1m", sequence=None))
        for event in reversed(events):
            self.archive.collect(event)
        self.assertCountEqual(self.archive.replay(AT), events)
        self.assertEqual([row.sequence for row in self.archive.replay(AT)
                          if row.interval == "tick" and not row.adjusted
                          and row.source == "demo"], [0, 1])

    def test_concurrent_redelivery_is_idempotent(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(self.archive.collect, [TICK] * 32)), 1)
        self.assertEqual(self.archive.replay(AT), (TICK,))

    def test_unknown_or_reversed_times_and_invalid_fields_are_rejected(self):
        naive = AT.replace(tzinfo=None)
        for name, value in (
            ("observed_at", naive), ("published_at", None), ("received_at", AT - MINUTE),
            ("available_at", AT - MINUTE), ("observed_at", AT + MINUTE),
            ("published_at", AT + MINUTE), ("source", ""), ("source_id", "\n"),
            ("symbol", " "), ("interval", ""), ("market", None), ("sequence", None),
            ("sequence", -1), ("sequence", True), ("adjusted", 1),
            ("version", False), ("version", 0), ("value", True), ("value", 1.1),
        ):
            with self.subTest(field=name), self.assertRaises(ValueError):
                replace(TICK, **{name: value})
        with self.assertRaises(ValueError):
            self.archive.replay(naive)
        with self.assertRaises(TypeError):
            self.archive.collect(None)

    def test_restore_preserves_history_and_is_independent(self):
        self.archive.collect(CORRECTION)
        self.archive.collect(TICK)
        blob = self.archive.backup()
        copied = MarketArchive.restore(blob)
        self.assertFalse(copied.collect(TICK))
        self.assertEqual(copied.replay(AT), (TICK,))
        self.assertEqual(copied.replay(AT + 3 * MINUTE), (CORRECTION,))
        self.assertEqual(copied.backup(), blob)
        copied.collect(replace(TICK, sequence=1))
        self.assertEqual(self.archive.backup(), blob)

    def test_unserializable_fields_cannot_prevent_backup_of_earlier_events(self):
        self.archive.collect(TICK)
        limit = sys.get_int_max_str_digits()
        if limit:
            for name in ("version", "sequence", "value"):
                with self.assertRaises(ValueError):
                    self.archive.collect(replace(TICK, **{name: 10**limit}))
        # 일부 Python 버전은 1초 미만의 오프셋을 읽을 때 UTC로 반올림한다.
        local = AT.astimezone(timezone(timedelta(microseconds=1)))
        if datetime.fromisoformat(local.isoformat()) != local:
            with self.assertRaises(ValueError):
                self.archive.collect(replace(TICK, observed_at=local, sequence=1))
        self.assertEqual(MarketArchive.restore(self.archive.backup()).replay(AT), (TICK,))

    def test_restore_rejects_corruption_wrong_format_duplicates_and_invalid_rows(self):
        self.archive.collect(TICK)
        blob = self.archive.backup()
        version, rows = json.loads(blob[32:])
        invalid = [b"", blob[:-1], blob[:40] + b"x" + blob[41:]]
        for contents in ([version + 1, rows], [version, rows + rows],
                         [version, rows + [{}]], [version, [dict(rows[0], value=True)]]):
            payload = json.dumps(contents, separators=(",", ":")).encode()
            invalid.append(sha256(payload).digest() + payload)
        for data in invalid:
            with self.assertRaises(ValueError):
                MarketArchive.restore(data)
        self.assertEqual(self.archive.backup(), blob)
