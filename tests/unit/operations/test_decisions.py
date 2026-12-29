import unittest
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

from backend.operations import (
    Extension, Fault, HeartbeatMonitor, RecoveryChecks, ShutdownChecks, Task,
    assess_recovery, assess_shutdown,
)


KST = timezone(timedelta(hours=9))
FRIDAY = datetime(2026, 12, 4, 6, tzinfo=KST)
MIDNIGHT = FRIDAY + timedelta(hours=18)
DONE = ShutdownChecks(
    post_market_done=True, mandatory_done=True, research_done=True, pc_idle=True,
    orders_resolved=True, holdings_approved=True, accounts_reconciled=True,
    saved=True, backup_verified=True,
)
MATCHED = RecoveryChecks(
    previously_authorized=True, authenticated=True, quotes_fresh=True,
    orders_matched=True, fills_matched=True, balances_matched=True,
    gaps_restored=True, risk_monitored=True, limits_checked=True,
    other_locks_clear=True, regular_session=True, permissions_valid=True,
)


class ShutdownTests(unittest.TestCase):
    def test_idle_or_mandatory_wait_is_not_done(self):
        self.assertFalse(assess_shutdown(FRIDAY, FRIDAY, ShutdownChecks(pc_idle=True)).can_shutdown)
        at = FRIDAY.replace(hour=23)
        self.assertTrue(assess_shutdown(FRIDAY, at, DONE).can_shutdown)
        for field in ("orders_resolved", "post_market_done", "mandatory_done", "pc_idle",
                      "holdings_approved", "accounts_reconciled", "saved", "backup_verified"):
            with self.subTest(field=field):
                blocked = assess_shutdown(FRIDAY, at, replace(DONE, **{field: False}))
                self.assertEqual(blocked.blockers, (field,))

    def test_only_ongoing_research_extends_to_two(self):
        for task in (Task.TRAINING, Task.BACKTEST, Task.COLLECTION, None):
            checks = replace(DONE, research_done=False, ongoing_at_midnight=task)
            extension = task in (Task.TRAINING, Task.BACKTEST)
            result = assess_shutdown(FRIDAY, MIDNIGHT, checks)
            self.assertEqual(result.stop_research, not extension)
            self.assertFalse(result.can_shutdown)
            deadline = MIDNIGHT + timedelta(hours=2 if extension else 0)
            self.assertEqual(result.deadline, deadline)
            stopped = assess_shutdown(FRIDAY, deadline, checks)
            self.assertTrue(stopped.stop_research)
            self.assertEqual(stopped.blockers, ("stopped_and_checkpoint_verified",))
            saved = replace(checks, stopped_and_checkpoint_verified=True)
            self.assertTrue(assess_shutdown(FRIDAY, deadline, saved).can_shutdown)
            busy = assess_shutdown(FRIDAY, deadline, replace(saved, pc_idle=False))
            self.assertTrue(busy.stop_research)
            self.assertFalse(busy.can_shutdown)

    def test_start_day_and_korean_time_apply_after_midnight(self):
        checks = replace(DONE, research_done=False, ongoing_at_midnight=Task.TRAINING)
        for until in (time(0), time(1, 15)):
            result = assess_shutdown(
                FRIDAY.astimezone(timezone.utc), MIDNIGHT, checks,
                extensions={4: Extension(until=until), 5: Extension()},
            )
            self.assertEqual(result.deadline.timetz().replace(tzinfo=None), until)
        with self.assertRaises(ValueError):
            Extension(until=time(2, 1))
        with self.assertRaises(ValueError):
            assess_shutdown(FRIDAY, MIDNIGHT, checks, extensions={7: Extension()})
        with self.assertRaises(ValueError):
            assess_shutdown(FRIDAY, MIDNIGHT.replace(tzinfo=None), checks)


class RecoveryTests(unittest.TestCase):
    def test_network_thresholds_without_rounding(self):
        for seconds, approval, reevaluation in (
            (300, False, False), (300.000001, False, True), (301, False, True),
            (1799, False, True), (1800, True, False),
        ):
            with self.subTest(seconds=seconds):
                times = dict(disconnected_at=FRIDAY, restored_at=FRIDAY + timedelta(seconds=seconds))
                result = assess_recovery({Fault.NETWORK}, MATCHED, **times)
                self.assertEqual(result.requires_approval, approval)
                self.assertEqual(result.requires_reevaluation, reevaluation)
                self.assertEqual(result.ready, not (approval or reevaluation))
                self.assertTrue(result.discard_pending_signals)
                checks = replace(
                    MATCHED, reauthenticated=approval, approved_after_verification=approval,
                    strategy_reassessed=reevaluation, risk_reassessed=reevaluation,
                )
                ready = assess_recovery({Fault.NETWORK}, checks, **times)
                self.assertTrue(ready.ready)
                self.assertFalse(ready.order_allowed or ready.resend_allowed)

    def test_unknown_duration_and_unconfirmed_reconnection(self):
        self.assertTrue(assess_recovery({Fault.NETWORK}, MATCHED, restored_at=FRIDAY).requires_approval)
        approved = replace(MATCHED, reauthenticated=True, approved_after_verification=True)
        self.assertIn("network_unconfirmed", assess_recovery({Fault.NETWORK}, approved).blockers)
        with self.assertRaises(ValueError):
            assess_recovery({Fault.NETWORK}, MATCHED, disconnected_at=MIDNIGHT, restored_at=FRIDAY)
        for faults in (set(), {"other"}):
            with self.assertRaises(ValueError):
                assess_recovery(faults, MATCHED)

    def test_all_faults_and_other_locks_still_apply_after_approval(self):
        faults = {Fault.DATA_CORRUPTION, Fault.UNKNOWN_ORDER, Fault.CRASH, Fault.API}
        recovered = replace(
            MATCHED, broker_restored=True, affected_accounts_matched=True, backup_verified=True,
            origin_order_confirmed=True, restarted_and_reported=True, reconstruction_verified=True,
        )
        pending = assess_recovery(faults, recovered)
        self.assertEqual(pending.blockers, ("reauthenticated", "approved_after_verification"))
        approved = replace(recovered, reauthenticated=True, approved_after_verification=True)
        self.assertTrue(assess_recovery(faults, approved).ready)
        for name in (
            "approved_after_verification", "reconstruction_verified", "origin_order_confirmed",
            "other_locks_clear", "regular_session", "permissions_valid", "previously_authorized",
            "orders_matched", "broker_restored", "balances_matched", "backup_verified",
        ):
            # 참인 정수도 승인과 대조를 대신할 수 없다.
            locked = assess_recovery(faults, replace(approved, **{name: 1}))
            self.assertEqual(locked.blockers, (name,))
            self.assertFalse(locked.ready or locked.resend_allowed)

    def test_api_storage_and_network_checks_are_independent(self):
        self.assertFalse(assess_recovery({Fault.API}, MATCHED).ready)
        matched = replace(MATCHED, broker_restored=True, affected_accounts_matched=True)
        self.assertTrue(assess_recovery({Fault.API}, matched).ready)
        result = assess_recovery(
            {Fault.NETWORK, Fault.STORAGE}, matched,
            disconnected_at=FRIDAY, restored_at=FRIDAY + timedelta(minutes=1),
        )
        self.assertEqual(result.blockers, ("storage_restored", "backup_verified"))

    def test_training_checkpoint_does_not_release_other_locks(self):
        only = assess_recovery({Fault.TRAINING}, MATCHED)
        self.assertFalse(only.ready or only.resume_training or only.discard_pending_signals)
        verified = replace(MATCHED, training_checkpoint_verified=True)
        self.assertTrue(assess_recovery({Fault.TRAINING}, verified).resume_training)
        combined = assess_recovery({Fault.TRAINING, Fault.CRASH}, verified)
        self.assertFalse(combined.ready or combined.resume_training)


class HeartbeatTests(unittest.TestCase):
    def test_distinct_warning_and_urgent_once_per_gap(self):
        monitor = HeartbeatMonitor(FRIDAY)
        last = FRIDAY.replace(hour=9)
        monitor.receive(last)
        alerts = [monitor.check(last + timedelta(minutes=i)) for i in (5, 10, 15, 20)]
        self.assertEqual([a.level if a else None for a in alerts], [None, "warning", "urgent", None])
        self.assertEqual(alerts[2].last_received, last)
        monitor.stop()
        self.assertIsNone(monitor.check(MIDNIGHT))
        self.assertIsNone(HeartbeatMonitor(None).check(MIDNIGHT))

    def test_missed_boot_warning_cancelled_by_first_signal(self):
        monitor = HeartbeatMonitor(FRIDAY)
        alert = monitor.check(FRIDAY + timedelta(minutes=10))
        self.assertEqual((alert.level, alert.silent_since, alert.last_received), ("warning", FRIDAY, None))
        monitor.receive(FRIDAY + timedelta(minutes=12))
        self.assertIsNone(monitor.check(FRIDAY + timedelta(minutes=15)))
        self.assertEqual(monitor.check(FRIDAY + timedelta(minutes=22)).level, "warning")
        with self.assertRaises(ValueError):
            monitor.receive(FRIDAY)
