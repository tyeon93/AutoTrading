"""INT-001 · T03/T01 가상 인증 경계와 차단 계좌의 잔고 비노출."""

import unittest
from datetime import datetime, timedelta, timezone

from backend.api import review_balances
from backend.brokers import VirtualReply
from backend.database import SettingsStore
from backend.security import ApprovalBook, CredentialRef
from tests.integration.test_account_scopes import sample_settings


START = datetime(2026, 12, 28, tzinfo=timezone.utc)
NOW = START + timedelta(seconds=10)
END = NOW + timedelta(minutes=1)


class OfflineAccessTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SettingsStore())
        data = sample_settings()
        data["keys"][0]["date"] = "2026-12-27"
        settings = self.store.migrate("demo", data)
        self.a, self.b, self.live = (plan.scope for plan in settings.accounts)
        self.schedule = settings.schedules[1]
        self.reader = CredentialRef(self.a, END, status="active", read_allowed=True)
        self.zero = VirtualReply(self.a, START, "ok", {"output2": [{"tot_evlu_amt": "0"}]})
        self.hidden = VirtualReply(self.b, START, "ok", {"Output_0": {"tot_aet_amt": "73519"}})

    def review(self, credentials):
        return review_balances(
            self.store, "demo", "paper", credentials, [self.hidden, self.zero],
            started_at=START, now=NOW,
        )

    def test_schedule_dates_do_not_grant_or_revoke_read_access(self):
        # 일정이 지난 계좌에도 유효한 인증이 있고, 미래 일정 계좌는 인증이 없다.
        result = self.review([self.reader])
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.summary.expected_scopes, (self.a, self.b))
        self.assertEqual(result.summary.snapshots, (self.zero.snapshot,))
        self.assertEqual(result.reasons, ((self.b, "read_denied"),))
        self.assertIsNone(result.summary.total_krw)
        self.assertNotIn("73519", repr(result))
        self.assertIs(result.order_allowed, False)
        self.assertIs(result.risk_increase_allowed, False)
        self.assertIn("orders_disabled", result.order_blocks)
        self.assertIn("balance_incomplete", result.order_blocks)

    def test_expiry_at_review_time_and_unconfirmed_access_hide_supplied_amount(self):
        cutoff = NOW.astimezone(timezone(timedelta(hours=9)))
        for ref in (
            CredentialRef(self.b, cutoff, status="active", read_allowed=True),
            CredentialRef(self.b, None, status="active", read_allowed=True),
            CredentialRef(self.b, END, status="revoked", read_allowed=True),
            CredentialRef(self.b, END, status="unknown", read_allowed=True),
            CredentialRef(self.b, END, status="active", read_allowed=False),
        ):
            with self.subTest(status=ref.status, expiry=ref.expires_at, read=ref.read_allowed):
                result = self.review([ref])
                self.assertEqual(result.status, "unavailable")
                self.assertEqual(result.summary.snapshots, ())
                self.assertIsNone(result.summary.total_krw)
                self.assertEqual(result.reasons, (
                    (self.a, "read_denied"), (self.b, "read_denied"),
                ))
                self.assertNotIn("73519", repr(result))

    def test_approval_and_schedule_cannot_substitute_for_a_credential(self):
        book = ApprovalBook()
        rid = book.open(self.b, policy_version=1, expires_at=END, now=START)
        decision = book.decide(
            rid, "approve", scope=self.b, policy_version=1, now=NOW,
            authenticated=True, connected=True, conditions_met=True,
        )
        self.assertTrue(decision.recorded)
        for substitute in (decision, self.schedule):
            with self.subTest(kind=type(substitute)), self.assertRaises((TypeError, ValueError)):
                self.review([self.reader, substitute])

    def test_duplicate_scope_or_other_environment_cannot_supply_authority(self):
        for scope in (self.a, self.live):
            extra = CredentialRef(scope, END, status="active", read_allowed=True)
            with self.subTest(scope=scope), self.assertRaises((TypeError, ValueError)) as error:
                self.review([self.reader, extra])
            self.assertNotIn(str(extra.ref_id), str(error.exception))
            self.assertNotIn("73519", str(error.exception))
