"""T04·T06 · 복원본의 당시 가격으로 가상 체결 원장을 다시 대조한다."""

import unittest
from dataclasses import replace
from datetime import timedelta

from backend.database import SettingsStore
from backend.market_data import DriveBudget, MarketArchive, MarketEvent
from backend.portfolio import AllocationPolicy, Ledger
from tests.integration.test_account_scopes import AT, sample_settings


class ReplayLedgerTests(unittest.TestCase):
    def test_correction_does_not_reprice_a_prior_fill(self):
        with SettingsStore() as store:
            a, b, _ = store.migrate("demo", sample_settings()).accounts
        original = MarketEvent(
            "demo", "source1", "KRX", "ABC", "tick", AT, AT, AT, AT, 1, 10000, sequence=1
        )
        later = AT + timedelta(minutes=1)
        updated = replace(
            original, version=2, published_at=later, received_at=later, available_at=later,
            value=12000,
        )
        archive = MarketArchive()
        for event in (original, updated):
            self.assertTrue(archive.collect(event))
        data = archive.backup()
        budget = DriveBudget("local", 4 * len(data), 0, 4 * len(data))
        self.assertTrue(budget.reserve("copy", len(data), temporary_bytes=len(data)))
        self.assertFalse(budget.reserve("overflow", 1))
        copy = MarketArchive.restore(data)
        budget.commit("copy", len(data))
        self.assertEqual(budget.available_bytes, len(data))
        ledger = Ledger([a.scope, b.scope], "2026-12")
        ledger.cash_event(a.scope, "deposit", AT, "deposit", 50000)
        ledger.cash_event(a.scope, "approval", AT, "allocate", 30000, strategy="balanced")
        for source, first in ((archive, True), (copy, False)):
            price, = source.replay(AT)
            self.assertEqual(price.value, 10000)
            self.assertEqual(
                ledger.fill(a.scope, "fill", AT, "buy", price.symbol, "balanced",
                            2, price.value, fee=100),
                first,
            )
        current, = copy.replay(later)
        position = ledger.position(a.scope, "ABC", "balanced")
        self.assertEqual(position.average_price, 10000)
        self.assertEqual(position.trading_net(current.value), 3900)
        self.assertTrue(ledger.reconcile(a.scope, 29900, {"ABC": 2}))
        policy = AllocationPolicy(80, 10, 10, 3000, 0)
        with self.assertRaises(ValueError):
            ledger.preview(policy)
        self.assertTrue(ledger.reconcile(b.scope, 0, {}))
        self.assertEqual(ledger.preview(policy).realized_net, 0)
        ledger.fill(a.scope, "sell", later, "sell", "ABC", "balanced", 1, current.value, tax=50)
        self.assertTrue(ledger.reconcile(a.scope, 41850, {"ABC": 1}))
        plan = ledger.preview(policy)
        self.assertEqual(plan.realized_net, 1900)
        ledger.close(plan, approve=False)
        self.assertEqual(ledger.carry, 1900)
        with self.assertRaises(ValueError):
            ledger.close(plan, approve=True, risk_ok=True, available_krw=1900)
