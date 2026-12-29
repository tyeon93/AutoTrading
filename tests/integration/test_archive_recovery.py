"""T04·T05 · 백업 실패에서 재기동, 검증본 복원과 사용자 확인까지."""

import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.market_data import MarketArchive, MarketEvent
from backend.operations import EmergencyLog, Fault, ShutdownChecks, Stage, Task
from tests.integration.test_account_scopes import AT


class ArchiveRecoveryTests(unittest.TestCase):
    def test_failed_backup_preserves_prior_copy_and_unconfirmed_log(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        archive = MarketArchive()
        event = MarketEvent("demo", "bar1", "KRX", "ABC", "1m", AT, AT, AT, AT, 1, 100)
        archive.collect(event)
        verified = archive.backup()
        failed = EmergencyLog(root, AT)
        failed.record(AT, Task.BACKUP, Stage.STARTED)
        with self.assertRaises(ValueError):
            MarketArchive.restore(verified[:-1])
        failed.record(AT, Task.BACKUP, Stage.FAILED, reason=Fault.DATA_CORRUPTION)
        later = AT + timedelta(hours=9)
        restarted = EmergencyLog(root, later)
        recovered = MarketArchive.restore(verified).replay(AT) == (event,)
        self.assertTrue(recovered)
        self.assertFalse(restarted.mark_recovered(
            failed.run_id, recovery_verified=recovered, user_confirmed=False
        ))
        checks = ShutdownChecks(
            post_market_done=True, mandatory_done=True, research_done=True,
            pc_idle=True, orders_resolved=True, holdings_approved=True,
            accounts_reconciled=True, saved=True, backup_verified=recovered,
        )
        self.assertTrue(restarted.close(later, checks).can_shutdown)
        report, = EmergencyLog.reports(root)
        self.assertEqual(report.run_id, failed.run_id)
        self.assertEqual(report.last_fault, Fault.DATA_CORRUPTION)
        confirmed = EmergencyLog(root, later)
        self.assertTrue(confirmed.mark_recovered(
            report.run_id, recovery_verified=recovered, user_confirmed=True
        ))
        self.assertTrue(confirmed.close(later, checks).can_shutdown)
        self.assertEqual(EmergencyLog.reports(root), ())
