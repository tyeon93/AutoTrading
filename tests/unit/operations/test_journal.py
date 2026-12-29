import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from backend.operations import EmergencyLog, Fault, Stage, Task
from tests.unit.operations.test_decisions import DONE, FRIDAY, MIDNIGHT


class EmergencyLogTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.log = EmergencyLog(self.root, FRIDAY)

    def files(self):
        return sorted((self.root / "ops-emergency").glob(self.log.run_id + "-*.jsonl"))

    def test_normal_shutdown_keeps_other_files_and_seals_run(self):
        other = self.root / "ops-emergency" / "audit.jsonl"
        other.write_bytes(b"audit")
        self.log.record(FRIDAY, Task.COLLECTION, Stage.STARTED)
        self.log.record(FRIDAY, Task.COLLECTION, Stage.COMPLETED)
        self.assertFalse(self.log.close(FRIDAY, replace(DONE, saved=False)).can_shutdown)
        self.assertEqual(len(self.files()), 1)
        self.assertTrue(self.log.close(FRIDAY, DONE).can_shutdown)
        self.assertEqual(self.files(), [])
        self.assertEqual(other.read_bytes(), b"audit")
        with self.assertRaises(ValueError):
            self.log.record(FRIDAY, Task.COLLECTION, Stage.STARTED)

    def test_damaged_tail_after_midnight_protects_both_dates(self):
        self.log.record(FRIDAY, Task.RECONCILIATION, Stage.STARTED)
        self.log.record(FRIDAY, Task.RECONCILIATION, Stage.COMPLETED)
        self.log.record(FRIDAY, Task.TRAINING, Stage.STARTED)
        self.log.record(MIDNIGHT.astimezone(timezone.utc), Task.TRAINING, Stage.CHECKPOINT)
        self.assertEqual(len(self.files()), 2)
        with self.files()[-1].open("ab") as tail:
            tail.write(b"[")
        report, = EmergencyLog.reports(self.root)
        self.assertEqual(report.last_saved_at, MIDNIGHT)
        self.assertEqual(report.unknown_since, MIDNIGHT)
        self.assertTrue(report.damaged)
        self.assertEqual(report.last_checkpoint, Task.TRAINING)
        self.assertEqual(report.completed, (Task.RECONCILIATION,))
        self.assertEqual(report.in_progress, (Task.TRAINING,))
        restarted = EmergencyLog(self.root, MIDNIGHT)
        restarted.close(MIDNIGHT, DONE)
        self.assertEqual(EmergencyLog.reports(self.root), (report,))
        self.assertEqual(len(self.files()), 2)

    def test_crash_cleanup_needs_verified_recovery_confirmation_and_clean_shutdown(self):
        self.log.record(FRIDAY, Task.ORDER, Stage.STARTED)
        self.log.record(FRIDAY, Task.ORDER, Stage.FAILED, reason=Fault.UNKNOWN_ORDER)
        for verified, confirmed in ((True, False), (False, True), (1, True)):
            restarted = EmergencyLog(self.root, FRIDAY)
            self.assertFalse(restarted.mark_recovered(
                self.log.run_id, recovery_verified=verified, user_confirmed=confirmed,
            ))
            restarted.close(FRIDAY, DONE)
            report, = EmergencyLog.reports(self.root)
            self.assertEqual(report.last_fault, Fault.UNKNOWN_ORDER)
            self.assertFalse(report.recovered_and_confirmed)
        restarted = EmergencyLog(self.root, FRIDAY)
        self.assertTrue(restarted.mark_recovered(
            self.log.run_id, recovery_verified=True, user_confirmed=True,
        ))
        self.assertFalse(restarted.close(FRIDAY, replace(DONE, backup_verified=False)).can_shutdown)
        self.assertEqual(len(self.files()), 1)
        restarted.close(FRIDAY, DONE)
        self.assertEqual(self.files(), [])

    def test_confirmation_cannot_delete_changed_log(self):
        restarted = EmergencyLog(self.root, FRIDAY)
        restarted.mark_recovered(self.log.run_id, recovery_verified=True, user_confirmed=True)
        with self.files()[0].open("ab") as stream:
            stream.write(b"[")
        restarted.close(FRIDAY, DONE)
        report, = EmergencyLog.reports(self.root)
        self.assertTrue(report.damaged)
        self.assertFalse(report.recovered_and_confirmed)

    def test_log_failure_preserves_previous_record_and_blocks_close(self):
        self.log.record(FRIDAY, Task.BACKUP, Stage.STARTED)
        before = self.files()[0].read_bytes()
        with patch("backend.operations.journal._store", side_effect=OSError):
            with self.assertRaises(OSError):
                self.log.record(FRIDAY, Task.BACKUP, Stage.COMPLETED)
        self.assertEqual(self.files()[0].read_bytes(), before)
        self.assertFalse(self.log.close(FRIDAY, DONE).can_shutdown)
        report, = EmergencyLog.reports(self.root)
        self.assertEqual(report.in_progress, (Task.BACKUP,))

    def test_failed_close_flush_does_not_hide_interrupted_run(self):
        with patch("backend.operations.journal.os.fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                self.log.close(FRIDAY, DONE)
        report, = EmergencyLog.reports(self.root)
        self.assertEqual(report.run_id, self.log.run_id)
        self.assertFalse(report.recovered_and_confirmed)
        self.assertTrue(self.log.close(FRIDAY, DONE).can_shutdown)

    def test_unresolved_order_overrides_done_flags(self):
        self.log.record(FRIDAY, Task.ORDER, Stage.STARTED)
        self.assertFalse(self.log.close(FRIDAY, DONE).can_shutdown)
        self.log.record(FRIDAY, Task.ORDER, Stage.FAILED, reason=Fault.NETWORK)
        self.assertFalse(self.log.close(FRIDAY, DONE).can_shutdown)
        with self.assertRaises(ValueError):
            self.log.record(FRIDAY, Task.ORDER, Stage.COMPLETED)
        self.log.record(FRIDAY, Task.ORDER, Stage.RECOVERED)
        self.assertTrue(self.log.close(FRIDAY, DONE).can_shutdown)

    def test_paused_research_needs_saved_checkpoint(self):
        self.log.record(FRIDAY, Task.BACKTEST, Stage.STARTED)
        deadline = MIDNIGHT + timedelta(hours=2)
        checks = replace(DONE, research_done=False, ongoing_at_midnight=Task.BACKTEST,
                         stopped_and_checkpoint_verified=True)
        self.assertFalse(self.log.close(deadline, checks).can_shutdown)
        self.log.record(deadline, Task.BACKTEST, Stage.CHECKPOINT)
        self.assertTrue(self.log.close(deadline, checks).can_shutdown)

    def test_invalid_rows_and_sync_paths_rejected(self):
        path, = self.files()
        start = path.read_bytes()
        with self.assertRaises(ValueError):
            self.log.record(FRIDAY, "raw", Stage.STARTED)
        with self.assertRaises(ValueError):
            self.log.record(FRIDAY, Task.TRAINING, Stage.FAILED, reason="raw")
        with self.assertRaises(ValueError):
            self.log.record(FRIDAY, Task.TRAINING, Stage.COMPLETED)
        self.assertEqual(path.read_bytes(), start)
        sync = self.root / "OneDrive-demo"
        sync.mkdir()
        with self.assertRaises(ValueError):
            EmergencyLog(sync, FRIDAY)
        self.assertFalse(any(sync.iterdir()))
        with self.assertRaises(ValueError):
            EmergencyLog(self.root.parent, FRIDAY)

    def test_lost_previous_day_file_blocks_cleanup(self):
        self.log.record(FRIDAY, Task.TRAINING, Stage.STARTED)
        self.log.record(MIDNIGHT, Task.TRAINING, Stage.COMPLETED)
        self.files()[0].write_bytes(b"")
        with self.assertRaises(ValueError):
            self.log.close(MIDNIGHT, DONE)
        report, = EmergencyLog.reports(self.root)
        self.assertTrue(report.damaged)
        self.assertIsNone(report.last_saved_at)
