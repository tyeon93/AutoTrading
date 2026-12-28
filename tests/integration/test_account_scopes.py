"""DB-001 · API-001 · SEC-001의 계좌 범위 호환성. 실제 연결은 사용하지 않는다."""

import json
import unittest
from datetime import datetime, timedelta, timezone

from backend.brokers import VirtualReply, query_balances
from backend.contracts import AccountScope
from backend.database import SettingsStore
from backend.security import CredentialRef, is_allowed


AT = datetime(2026, 12, 28, tzinfo=timezone.utc)


def sample_settings():
    """kr-stock-lab-1 형식. 두 회사에서 같은 별칭을 쓰고 예정액은 잔고와 다르다."""
    return {
        "accounts": [
            dict(id="a", b=0, mode="모의", name="연구", key="k1", amount=400),
            dict(id="b", b=1, mode="모의", name="연구", key="k2", amount=600),
            dict(id="c", b=1, mode="실전", name="연구", key="k2", amount=0),
        ],
        "keys": [
            dict(id="k1", b=0, mode="모의", name="일정", date="", history=[]),
            dict(id="k2", b=1, mode="모의", name="일정", date="2027-01-01", history=[]),
        ],
        "ratios": [
            [60, 40], [50, 50], [30, 40, 30], [80, 10, 10], [6, 12],
            [15, 20, 12], [30, 40, 30], [10, 10, 10], [15, 15, 10, 25, 20, 15],
            [20, 25, 25, 10, 10, 10], [20, 20, 20, 10, 10, 10, 10],
        ],
        "capital": 1000,
        "days": 30,
    }


class AccountScopeIntegrationTests(unittest.TestCase):
    def setUp(self):
        raw = json.dumps(sample_settings())
        with SettingsStore() as store:
            store.migrate("demo", json.loads(raw))
            with store.copy() as restored:
                self.settings = restored.load("demo")

    def test_restore_preserves_scopes_and_quarantines_wrong_environment_link(self):
        a, b, c = self.settings.accounts
        self.assertEqual(a.scope, AccountScope("paper", "kis", "a"))
        self.assertEqual(b.scope, AccountScope("paper", "nh", "b"))
        self.assertEqual(c.scope, AccountScope("live", "nh", "c"))
        self.assertEqual((a.schedule_id, b.schedule_id, c.schedule_id), ("k1", "k2", None))
        self.assertEqual(self.settings.pending, (c,))
        self.assertEqual(c.pending_reason, "scope_mismatch")

    def test_planned_amounts_never_replace_reported_balances(self):
        a, b, _ = self.settings.accounts
        scopes = [a.scope, b.scope]
        kis = VirtualReply(a.scope, AT, "ok", {"output2": [{"tot_evlu_amt": "0"}]})
        nh = VirtualReply(b.scope, AT, "ok", {"Output_0": {"tot_aet_amt": "300"}})
        self.assertEqual(query_balances(scopes, [nh, kis]).total_krw, 300)
        missing = query_balances(scopes, [kis])
        self.assertIsNone(missing.total_krw)
        self.assertEqual(missing.reasons, ((b.scope, "missing"),))
        self.assertEqual((a.amount, b.amount), (400, 600))

    def test_schedule_is_not_a_credential_and_read_permission_is_scoped(self):
        a, b, c = self.settings.accounts
        schedule = self.settings.schedules[1]
        self.assertEqual(b.schedule_id, schedule.id)
        self.assertFalse(is_allowed(schedule, b.scope, "read", now=AT))
        end = AT + timedelta(minutes=1)
        ref = CredentialRef(b.scope, end, status="active", read_allowed=True)
        self.assertTrue(is_allowed(ref, b.scope, "read", now=AT))
        for other in (a, c):
            self.assertFalse(is_allowed(ref, other.scope, "read", now=AT))
        self.assertFalse(is_allowed(ref, b.scope, "read", now=end))
        self.assertFalse(is_allowed(ref, b.scope, "order", now=AT))
