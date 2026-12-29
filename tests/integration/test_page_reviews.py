"""API-002 · 권한 대조 후의 연속 조회와 INT-001 집계를 함께 확인한다."""

import unittest
from datetime import timedelta
from unittest.mock import patch

from backend import brokers
from backend.api import review_pages
from backend.brokers import BalancePage
from backend.database import SettingsStore
from backend.security import CredentialRef
from tests.integration.test_account_scopes import AT, sample_settings


class PageReviewTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SettingsStore())
        plans = self.store.migrate("demo", sample_settings()).accounts
        self.a, self.b, self.live = (p.scope for p in plans)
        self.now = AT + timedelta(seconds=3)
        self.end = self.now + timedelta(minutes=1)
        self.refs = [CredentialRef(s, self.end, "active", True) for s in (self.a, self.b)]
        self.zero = BalancePage(
            self.a, "r1", 1, AT, success=True, tr_cont="D",
            payload={"output2": [{"tot_evlu_amt": "0", "dnca_tot_amt": "30"}]},
        )
        self.first = self.nh(self.b, 1, AT, more=True)
        self.last = self.nh(self.b, 2, self.now)

    @staticmethod
    def nh(scope, number, at, *, more=False, round_id="r1"):
        return BalancePage(
            scope, round_id, number, at, success=True,
            cts_flag="Y" if more else "N", cts="next" if more else "",
            payload={"Output_0": {"tot_aet_amt": "300", "dca": "20"}},
        )

    def review(self, pages, *, environment="paper", round_id="r1"):
        return review_pages(
            self.store, "demo", environment, self.refs, pages,
            started_at=AT, now=self.now, round_id=round_id,
        )

    def test_interleaved_pages_do_not_double_count_or_reuse_an_old_total(self):
        full = self.review([self.first, self.zero, self.last])
        self.assertEqual(full.summary.total_krw, 300)
        self.assertEqual([s.balance_krw for s in full.summary.snapshots], [0, 300])
        self.assertFalse(full.order_allowed or full.risk_increase_allowed)
        for pages, reason in (([self.zero, self.first], "incomplete"), ([self.zero], "missing")):
            partial = self.review(pages)
            self.assertIsNone(partial.summary.total_krw)
            self.assertEqual(partial.reasons, ((self.b, reason),))
            self.assertIn("balance_incomplete", partial.order_blocks)

    def test_expired_and_ungranted_pages_never_reach_the_adapter(self):
        self.refs = [CredentialRef(self.b, self.now, "active", True)]
        with patch.object(brokers, "normalize_pages") as normalize:
            result = self.review([self.zero, self.first, self.last])
            normalize.assert_not_called()
        self.assertEqual(result.status, "unavailable")
        self.assertEqual(result.reasons, ((self.a, "read_denied"), (self.b, "read_denied")))
        self.assertNotIn("300", repr(result))

    def test_live_label_requires_its_own_reference_and_keeps_orders_locked(self):
        live_page = self.nh(self.live, 1, AT)
        with self.assertRaises(ValueError):
            self.review([live_page], environment="live")
        self.refs = [CredentialRef(self.live, self.end, "active", True)]
        result = self.review([live_page], environment="live")
        self.assertEqual(result.summary.total_krw, 300)
        self.assertEqual(result.order_blocks, ("orders_disabled",))

    def test_boundary_rejects_foreign_pages_before_normalization(self):
        self.refs = []
        for page in (
            self.nh(self.live, 1, AT),
            self.nh(self.b, 1, AT, round_id="r2"),
            self.nh(self.b, 1, AT - timedelta(microseconds=1)),
            self.nh(self.b, 1, self.now + timedelta(microseconds=1)),
        ):
            with self.assertRaises(ValueError):
                self.review([self.zero, page])
        with self.assertRaises(ValueError):
            self.review([], round_id=" ")
        for invalid in ([self.zero, self.zero], [self.last]):
            with self.assertRaises(ValueError):
                self.review(invalid)
        for invalid in (None, [self.zero, object()]):
            with self.assertRaises(TypeError):
                self.review(invalid)
