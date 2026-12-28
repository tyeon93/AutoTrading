"""T03 · 가상 인증 참조와 검토 요청. 계좌, 시각, 권한은 모두 시험 입력이다."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone, tzinfo
from threading import Barrier
from uuid import uuid4

from backend.contracts import AccountScope, orders_enabled
from backend.security import ApprovalBook, CredentialRef, is_allowed


SCOPE = AccountScope("paper", "kis", "sample-a")
OTHERS = (
    AccountScope("live", "kis", "sample-a"),
    AccountScope("paper", "nh", "sample-a"),
    AccountScope("paper", "kis", "sample-b"),
)
NOW = datetime(2026, 12, 28, 9, tzinfo=timezone(timedelta(hours=9)))
END = NOW + timedelta(minutes=1)


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.ref = CredentialRef(SCOPE, END, status="active", read_allowed=True)

    def test_explicit_read_only_for_exact_scope(self):
        self.assertTrue(is_allowed(self.ref, SCOPE, "read", now=NOW))
        for scope in OTHERS:
            with self.subTest(scope=scope):
                self.assertFalse(is_allowed(self.ref, scope, "read", now=NOW))
        for action in ("order", "withdraw", "approve", "READ", "", None):
            with self.subTest(action=action):
                self.assertFalse(is_allowed(self.ref, SCOPE, action, now=NOW))

    def test_unverified_expiry_revocation_and_absent_permission(self):
        for ref in (
            None, object(), CredentialRef(SCOPE, END),
            CredentialRef(SCOPE, END, status="active"),
            CredentialRef(SCOPE, END, status="unknown", read_allowed=True),
            CredentialRef(SCOPE, None, status="active", read_allowed=True),
            CredentialRef(SCOPE, END, status="revoked", read_allowed=True),
        ):
            self.assertFalse(is_allowed(ref, SCOPE, "read", now=NOW))

    def test_expiry_excludes_exact_instant_across_time_zones(self):
        limit = END.astimezone(timezone.utc)
        before = limit - timedelta(microseconds=1)
        self.assertTrue(is_allowed(self.ref, SCOPE, "read", now=before))
        for instant in (limit, limit + timedelta(seconds=1), NOW.replace(tzinfo=None), None):
            self.assertFalse(is_allowed(self.ref, SCOPE, "read", now=instant))

    def test_invalid_inputs_cannot_create_a_read_grant(self):
        for scope in (AccountScope("simulation", "simulation", "A"),
                      AccountScope("paper", "other", "A"), None):
            with self.assertRaises(ValueError):
                CredentialRef(scope, END)
        for value in (NOW.replace(tzinfo=None), NOW.replace(tzinfo=tzinfo()), "today"):
            with self.assertRaises(ValueError):
                CredentialRef(SCOPE, value)
        with self.assertRaises(TypeError):
            CredentialRef(SCOPE, END, status="active", read_allowed=1)
        with self.assertRaises(FrozenInstanceError):
            self.ref.status = "unknown"

    def test_no_raw_value_in_fields_repr_or_exceptions(self):
        self.assertNotIn(SCOPE.account_id, repr(self.ref))
        self.assertNotIn(str(self.ref.ref_id), repr(self.ref))
        marker = "synthetic-input-only"
        for inputs in ({"token": marker}, {"ref_id": marker}, {"status": marker}):
            with self.assertRaises((ValueError, TypeError)) as failure:
                CredentialRef(SCOPE, END, **inputs)
            self.assertNotIn(marker, str(failure.exception))


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.book = ApprovalBook()
        self.rid = self.book.open(SCOPE, policy_version=1, expires_at=END, now=NOW)
        self.context = dict(scope=SCOPE, policy_version=1, now=NOW, authenticated=True,
                            connected=True, conditions_met=True)

    def decide(self, choice="approve", **changes):
        return self.book.decide(self.rid, choice, **(self.context | changes))

    def test_two_concurrent_decisions_have_one_winner(self):
        barrier = Barrier(2)

        def submit(choice):
            barrier.wait(timeout=5)
            return self.decide(choice)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, ("approve", "reject")))
        self.assertEqual(sum(r.recorded for r in results), 1)
        self.assertEqual(results[0].status, results[1].status)
        self.assertEqual(results[0].status, "approved" if results[0].recorded else "rejected")

    def test_replay_preserves_first_result_and_grants_no_permission(self):
        first = self.decide()
        self.assertTrue(first.recorded)
        replay = self.decide("reject", now=END)
        self.assertEqual(replay.status, "approved")
        self.assertEqual(replay.decided_at, NOW)
        self.assertFalse(replay.recorded)
        self.assertFalse(is_allowed(first, SCOPE, "read", now=NOW))
        self.assertIs(orders_enabled, False)

    def test_pending_and_decided_requests_are_scope_bound(self):
        for decided in (False, True):
            if decided:
                self.assertTrue(self.decide("reject").recorded)
            for scope in OTHERS:
                with self.assertRaises(PermissionError):
                    self.decide(scope=scope)
            for unverified in (False, 1, "yes"):
                with self.assertRaises(PermissionError):
                    self.decide(authenticated=unverified)
        for changes in ({"policy_version": 2}, {"policy_version": True}, {"connected": False}):
            with self.assertRaises(PermissionError):
                self.decide(**changes)
        self.assertEqual(self.decide().status, "rejected")

    def test_lost_validity_cannot_be_restored_by_resubmission(self):
        for changes, reason in (
            ({"policy_version": 2}, "policy_changed"),
            ({"policy_version": True}, "policy_changed"),
            ({"conditions_met": False}, "conditions_changed"),
            ({"conditions_met": 1}, "conditions_changed"),
            ({"connected": False}, "disconnected"),
            ({"now": END.astimezone(timezone.utc)}, "outside_window"),
            ({"now": NOW - timedelta(seconds=1)}, "outside_window"),
        ):
            with self.subTest(changes=changes):
                self.rid = self.book.open(SCOPE, policy_version=1, expires_at=END, now=NOW)
                invalid = self.decide(**changes)
                self.assertEqual(invalid.status, "invalidated")
                self.assertEqual(invalid.reason, reason)
                self.assertFalse(invalid.recorded)
                self.assertEqual(self.decide(), invalid)

    def test_unknown_request_restart_and_invalid_decisions(self):
        with self.assertRaises(PermissionError):
            ApprovalBook().decide(self.rid, "approve", **self.context)
        with self.assertRaises(PermissionError):
            self.book.decide(uuid4(), "approve", **self.context)
        with self.assertRaises(ValueError):
            self.book.open(SCOPE, policy_version=1, expires_at=NOW, now=NOW)
        with self.assertRaises(ValueError):
            self.decide(now=NOW.replace(tzinfo=None))
        for invalid in ("", True, "order"):
            with self.assertRaises(ValueError):
                self.decide(invalid)
        self.assertTrue(self.decide().recorded)
