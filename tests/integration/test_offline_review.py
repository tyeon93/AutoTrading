"""INT-001 · 복원한 계획에서 권한 확인, 부분 조회, 주문 차단까지 검증한다."""

import unittest
from datetime import datetime, timedelta, timezone

from backend.api import review_balances
from backend.brokers import VirtualReply
from backend.database import SettingsStore
from backend.security import CredentialRef
from tests.integration.test_account_scopes import sample_settings


START = datetime(2026, 12, 29, 9, tzinfo=timezone(timedelta(hours=9)))


def reader(scope):
    return CredentialRef(scope, START + timedelta(hours=1), "active", True)


class OfflineReviewTests(unittest.TestCase):
    def setUp(self):
        data = sample_settings()
        # 서로 다른 증권사에서 내부 ID와 별칭이 모두 같은 경우도 구분한다.
        data["accounts"][1]["id"] = "a"
        with SettingsStore() as original:
            self.saved = original.migrate("sample", data)
            self.store = self.enterContext(original.copy())
        self.assertEqual(self.store.migrate("sample", data), self.saved)
        self.kis, self.nh, self.live = (p.scope for p in self.saved.accounts)
        self.refs = [reader(self.nh), reader(self.kis)]

    def review(self, replies, start=START):
        return review_balances(
            self.store, "sample", "paper", self.refs, replies,
            started_at=start, now=start + timedelta(seconds=5),
        )

    def assert_locked(self, result):
        self.assertIs(result.order_allowed, False)
        self.assertIs(result.risk_increase_allowed, False)
        self.assertIn("orders_disabled", result.order_blocks)
        self.assertEqual("balance_incomplete" in result.order_blocks, not result.summary.complete)

    def test_zero_failure_and_recovery_never_reuse_a_previous_balance(self):
        rounds = (
            ("ok", "300", None, 300),
            ("failed", "300", "query_failed", None),
            ("timeout", "300", "timeout", None),
            ("partial", "300", "incomplete", None),
            (None, None, "missing", None),
            ("ok", "0", None, 0),
        )
        for minute, (outcome, amount, reason, total) in enumerate(rounds):
            with self.subTest(minute=minute, outcome=outcome):
                at = START + timedelta(minutes=minute)
                zero = VirtualReply(self.kis, at, "ok", {"output2": [{"tot_evlu_amt": "0"}]})
                replies = [zero]
                if outcome:
                    payload = {"Output_0": {"tot_aet_amt": amount}}
                    nh = VirtualReply(self.nh, at.astimezone(timezone.utc), outcome, payload)
                    replies.insert(0, nh)
                result = self.review(replies, at)
                self.assertEqual(result.summary.expected_scopes, (self.kis, self.nh))
                self.assertIn(zero.snapshot, result.summary.snapshots)
                self.assertEqual(result.summary.total_krw, total)
                self.assertEqual(result.status, "partial" if reason else "complete")
                self.assertEqual(result.reasons, ((self.nh, reason),) if reason else ())
                self.assert_locked(result)
        self.assertEqual(self.store.load("sample"), self.saved)

    def test_live_label_never_enables_orders_or_fills_a_paper_gap(self):
        live = VirtualReply(self.live, START, "ok", {"Output_0": {"tot_aet_amt": 200}})
        with self.assertRaises(ValueError):
            self.review([live])
        result = review_balances(
            self.store, "sample", "live", [reader(self.live)], [live],
            started_at=START, now=START,
        )
        self.assertEqual(result.summary.expected_scopes, (self.live,))
        self.assertEqual(result.summary.total_krw, 200)
        self.assert_locked(result)

    def test_unsupported_brokers_remain_in_scope_after_restoring_settings(self):
        data = sample_settings()
        for broker, key in ((2, "kb"), (3, "shinhan")):
            data["accounts"].append(
                dict(id=key, b=broker, mode="모의", name="연구", key="", amount=100)
            )
        with SettingsStore() as original:
            original.migrate("four", data)
            with original.copy() as store:
                a, b, _, c, d = (p.scope for p in store.load("four").accounts)
                result = review_balances(
                    store, "four", "paper", [reader(a), reader(b)],
                    [VirtualReply(a, START, "ok", {"output2": [{"tot_evlu_amt": 10}]})],
                    started_at=START, now=START,
                )
        self.assertEqual(result.summary.expected_scopes, (a, b, c, d))
        self.assertEqual(result.status, "partial")
        self.assertIsNone(result.summary.total_krw)
        self.assertEqual(result.reasons, (
            (b, "missing"), (c, "unsupported_broker"), (d, "unsupported_broker"),
        ))
        self.assert_locked(result)

    def test_rejected_import_does_not_shrink_a_later_review(self):
        changed = sample_settings()
        changed["accounts"].pop(1)
        with self.assertRaises(ValueError):
            self.store.migrate("sample", changed)
        result = self.review([])
        self.assertEqual(result.status, "unavailable")
        self.assertEqual(result.reasons, ((self.kis, "missing"), (self.nh, "missing")))
        self.assertIsNone(result.summary.total_krw)
        self.assert_locked(result)
