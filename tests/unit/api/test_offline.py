"""INT-001 · 가상 설정, 인증 참조와 한 회차의 응답으로만 조회를 판정한다."""

import unittest
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone, tzinfo
from unittest.mock import patch

from backend import brokers
from backend.api import BalanceReview, review_balances
from backend.brokers import VirtualReply
from backend.contracts import AccountScope
from backend.database import SettingsStore
from backend.security import CredentialRef


START = datetime(2026, 12, 28, 9, tzinfo=timezone(timedelta(hours=9)))
NOW = START.astimezone(timezone.utc) + timedelta(seconds=1)
TICK = timedelta(microseconds=1)
KIS = AccountScope("paper", "kis", "demo")
NH = AccountScope("paper", "nh", "demo")
LIVE = AccountScope("live", "kis", "demo")


def active(scope):
    return CredentialRef(scope, NOW + TICK, status="active", read_allowed=True)


def settings(*accounts):
    return {
        "accounts": [
            dict(id="demo", b=broker, mode=mode, name="연구", key="", amount=500)
            for broker, mode in accounts
        ],
        "keys": [],
        "ratios": [
            [60, 40], [50, 50], [30, 40, 30], [80, 10, 10], [6, 12],
            [15, 20, 12], [30, 40, 30], [10, 10, 10], [15, 15, 10, 25, 20, 15],
            [20, 25, 25, 10, 10, 10], [20, 20, 20, 10, 10, 10, 10],
        ],
        "capital": 1000,
        "days": 30,
    }


class OfflineReviewTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SettingsStore())
        self.store.migrate("source", settings((0, "모의"), (0, "실전"), (1, "모의")))
        self.refs = (active(KIS), active(NH))
        self.zero = VirtualReply(KIS, START, "ok", {"output2": [{"tot_evlu_amt": "0"}]})
        self.other = VirtualReply(NH, NOW, "ok", {"Output_0": {"tot_aet_amt": 321}})

    def review(self, **changes):
        args = dict(
            store=self.store, source_id="source", environment="paper",
            credentials=self.refs, replies=[self.other, self.zero], started_at=START, now=NOW,
        )
        return review_balances(**(args | changes))

    def test_complete_at_both_time_boundaries_keeps_locks(self):
        result = self.review()
        self.assertEqual(result.summary.expected_scopes, (KIS, NH))
        self.assertEqual(result.summary.total_krw, 321)
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.reasons, ())
        self.assertEqual(result.order_blocks, ("orders_disabled",))
        self.assertIs(result.order_allowed, False)
        self.assertIs(result.risk_increase_allowed, False)
        with self.assertRaises(FrozenInstanceError):
            result.reasons = ()
        for field in ("order_allowed", "risk_increase_allowed"):
            with self.subTest(field=field), self.assertRaises(TypeError):
                replace(result, **{field: True})

    def test_live_is_a_separate_virtual_scope(self):
        reply = VirtualReply(LIVE, NOW, "ok", {"output2": [{"tot_evlu_amt": 0}]})
        result = self.review(environment="live", credentials=[active(LIVE)], replies=[reply])
        self.assertEqual(result.summary.expected_scopes, (LIVE,))
        self.assertEqual(result.summary.total_krw, 0)
        self.assertIs(result.order_allowed, False)
        self.assertIs(result.risk_increase_allowed, False)

    def test_reasons_must_match_summary_on_construction_and_replacement(self):
        result = self.review(credentials=[active(NH)], replies=[VirtualReply(NH, NOW, "timeout")])
        denied, timeout = result.reasons
        self.assertEqual(replace(result), result)
        for reasons in (
            (), (denied,), (timeout, denied), ((LIVE, "read_denied"), timeout),
            (denied, (NH, "read_denied")), ((KIS, "unsupported_broker"), timeout),
            ((KIS, "demo-input"), timeout), [denied, timeout], (list(denied), timeout),
        ):
            with self.subTest(reasons=reasons):
                with self.assertRaises((ValueError, TypeError)) as exc:
                    BalanceReview(result.summary, reasons)
                self.assertNotIn("demo-input", str(exc.exception))
                with self.assertRaises((ValueError, TypeError)):
                    replace(result, reasons=reasons)

    def test_denied_reply_does_not_reach_query_or_result(self):
        ref = active(NH)
        for denied in (
            [], [replace(ref, expires_at=NOW)], [replace(ref, expires_at=None)],
            [replace(ref, status="revoked")], [replace(ref, read_allowed=False)],
        ):
            with self.subTest(denied=denied), patch.object(
                brokers, "query_balances", wraps=brokers.query_balances
            ) as query:
                result = self.review(credentials=[active(KIS), *denied])
                query.assert_called_once_with([KIS], [self.zero])
                self.assertEqual(result.summary.snapshots, (self.zero.snapshot,))
                self.assertEqual(result.summary.reasons, ((NH, "missing"),))
                self.assertEqual(result.reasons, ((NH, "read_denied"),))
                self.assertEqual(result.status, "partial")
                self.assertIsNone(result.summary.total_krw)
                self.assertEqual(result.order_blocks, ("orders_disabled", "balance_incomplete"))
                self.assertIs(result.order_allowed, False)
                self.assertIs(result.risk_increase_allowed, False)
                self.assertNotIn("321", repr(result))

    def test_nothing_readable_skips_query(self):
        with patch.object(brokers, "query_balances") as query:
            result = self.review(credentials=[])
            query.assert_not_called()
        self.assertEqual(result.status, "unavailable")
        self.assertEqual(result.reasons, ((KIS, "read_denied"), (NH, "read_denied")))
        self.assertEqual(result.summary.snapshots, ())
        self.assertIsNone(result.summary.total_krw)

    def test_unsupported_brokers_remain_in_the_expected_scopes(self):
        store = self.enterContext(SettingsStore())
        saved = store.migrate("source", settings((2, "모의"), (0, "모의"), (3, "모의")))
        kb, kis, shinhan = (p.scope for p in saved.accounts)
        result = self.review(store=store, credentials=[active(kis)], replies=[self.zero])
        self.assertEqual(result.summary.expected_scopes, (kb, kis, shinhan))
        self.assertEqual(result.reasons, ((kb, "unsupported_broker"), (shinhan, "unsupported_broker")))
        self.assertEqual(result.status, "partial")
        self.assertIsNone(result.summary.total_krw)

    def test_partial_alone_differs_from_failure_or_no_responses(self):
        for outcome, code, status in (
            ("partial", "incomplete", "partial"),
            ("timeout", "timeout", "unavailable"),
            ("failed", "query_failed", "unavailable"),
            (None, "missing", "unavailable"),
        ):
            with self.subTest(outcome=outcome):
                replies = () if outcome is None else (VirtualReply(NH, NOW, outcome),)
                result = self.review(replies=replies)
                self.assertEqual(result.status, status)
                self.assertEqual(result.reasons, ((KIS, "missing"), (NH, code)))
                self.assertIsNone(result.summary.total_krw)
                self.assertIs(result.order_allowed, False)
                self.assertIs(result.risk_increase_allowed, False)

    def test_refuses_unknown_source_environment_or_empty_selection(self):
        self.store.migrate("empty", settings())
        for change in (
            {"source_id": "unknown"}, {"source_id": "empty"}, {"environment": "simulation"},
            {"environment": ""}, {"environment": None},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review(credentials=[], replies=[], **change)

    def test_invalid_time_window_even_without_replies(self):
        for change in (
            {"started_at": NOW + TICK}, {"now": NOW.replace(tzinfo=None)},
            {"started_at": START.replace(tzinfo=None)},
            {"started_at": datetime.min.replace(tzinfo=START.tzinfo)},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review(replies=[], **change)

    def test_unusable_store_cannot_produce_a_balance(self):
        with SettingsStore() as closed:
            closed.migrate("source", settings((0, "모의")))
        with self.assertRaises(ValueError):
            self.review(store=closed, credentials=[], replies=[])

    def test_timezone_error_does_not_expose_raw_message(self):
        class BrokenZone(tzinfo):
            def utcoffset(self, dt):
                raise RuntimeError("demo-input")

        with self.assertRaises(ValueError) as exc:
            self.review(now=NOW.replace(tzinfo=BrokenZone()))
        self.assertNotIn("demo-input", str(exc.exception))

    def test_no_stale_or_future_reply_even_for_denied_scope(self):
        for instant in (START - TICK, NOW + TICK):
            with self.subTest(instant=instant), self.assertRaises(ValueError):
                self.review(credentials=[], replies=[VirtualReply(KIS, instant, "failed")])

    def test_rejects_duplicates_and_foreign_scopes_before_filtering(self):
        other = AccountScope("paper", "kis", "elsewhere")
        for change in (
            {"credentials": [active(KIS), active(KIS)]},
            {"credentials": [], "replies": [self.zero, VirtualReply(KIS, NOW, "timeout")]},
            {"credentials": [active(other)]}, {"credentials": [active(LIVE)]},
            {"replies": [VirtualReply(other, NOW, "failed")]},
            {"replies": [VirtualReply(LIVE, NOW, "failed")]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.review(**change)

    def test_rejects_wrong_input_types_without_echoing_values(self):
        for key in ("credentials", "replies"):
            for value in (None, {}, "demo-input", ["demo-input"]):
                with self.subTest(key=key, value=value), self.assertRaises(TypeError) as exc:
                    self.review(**{key: value})
                self.assertNotIn("demo-input", str(exc.exception))
