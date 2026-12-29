"""T05 · 통신이 복구되어도 미응답 계좌와 미확인 주문은 별도로 대조한다."""

import unittest
from datetime import timedelta

from backend.api import review_balances
from backend.brokers import VirtualReply
from backend.database import SettingsStore
from backend.operations import Fault, RecoveryChecks, assess_recovery
from backend.security import CredentialRef
from tests.integration.test_account_scopes import AT, sample_settings


class RecoveryIntegrationTests(unittest.TestCase):
    def test_reconnection_does_not_clear_missing_account_or_unknown_order(self):
        restored = AT + timedelta(minutes=2)
        with SettingsStore() as store:
            a, b, _ = store.migrate("demo", sample_settings()).accounts
            refs = [
                CredentialRef(p.scope, restored + timedelta(minutes=1), "active", True)
                for p in (a, b)
            ]
            zero = VirtualReply(a.scope, restored, "ok", {"output2": [{"tot_evlu_amt": 0}]})
            nh = VirtualReply(b.scope, restored, "ok", {"Output_0": {"tot_aet_amt": 300}})
            for replies in ([zero], [zero, nh]):
                review = review_balances(
                    store, "demo", "paper", refs, replies, started_at=restored, now=restored
                )
                checks = RecoveryChecks(
                    previously_authorized=True, authenticated=True, quotes_fresh=True,
                    orders_matched=True, fills_matched=True, gaps_restored=True,
                    risk_monitored=True, limits_checked=True, other_locks_clear=True,
                    regular_session=True, permissions_valid=True,
                    balances_matched=review.summary.complete and review.summary.total_krw == 300,
                )
                for faults in ({Fault.NETWORK}, {Fault.NETWORK, Fault.UNKNOWN_ORDER}):
                    result = assess_recovery(
                        faults, checks, disconnected_at=AT, restored_at=restored
                    )
                    self.assertEqual("balances_matched" in result.blockers, len(replies) == 1)
                    self.assertEqual(result.ready, len(replies) == 2 and len(faults) == 1)
                    self.assertEqual(result.requires_approval, Fault.UNKNOWN_ORDER in faults)
                    self.assertFalse(result.order_allowed or result.resend_allowed)
                    self.assertFalse(review.order_allowed or review.risk_increase_allowed)
