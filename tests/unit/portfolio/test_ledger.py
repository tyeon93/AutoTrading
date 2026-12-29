"""T06 · 계좌 귀속, 가상 증분 체결, 비용 정정과 원장 대조."""

import unittest
from datetime import datetime, timedelta, timezone
from fractions import Fraction

from backend.contracts import AccountScope
from backend.portfolio import AllocationPolicy, Ledger, allocate_won


A = AccountScope("paper", "kis", "a")
B = AccountScope("paper", "nh", "a")
AT = datetime(2025, 12, 31, 15, tzinfo=timezone.utc)  # 한국시간 1월 1일
POLICY = AllocationPolicy(80, 10, 10, 100000, 100000)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.book = Ledger([A], "2026-01")
        self.book.cash_event(A, "deposit", AT, "deposit", 500000)
        self.book.cash_event(A, "approval", AT, "allocate", 200000, strategy="balanced")

    def test_scope_boundary_and_duplicate_ids_on_different_brokers(self):
        for scopes in ([], [A, A], [A, AccountScope("live", "kis", "a")]):
            with self.assertRaises(ValueError):
                Ledger(scopes, "2026-01")
        with self.assertRaises(ValueError):
            self.book.cash(B)
        book = Ledger([A, B], "2026-01")
        for scope in (A, B):
            self.assertTrue(book.cash_event(scope, "same", AT, "deposit", 1000))
        self.assertEqual((book.cash(A), book.cash(B)), (1000, 1000))

    def test_approved_principal_and_unassigned_withdrawals(self):
        book = self.book
        book.cash_event(A, "out", AT, "withdraw", 100000)
        self.assertEqual((book.principal, book.unassigned(A), book.cash(A)),
                         (200000, 200000, 400000))
        with self.assertRaises(ValueError):
            book.cash_event(A, "unapproved", AT, "withdraw", 200001)
        with self.assertRaises(ValueError):
            book.cash_event(A, "wrong", AT, "recover", 30000, strategy="research")
        book.cash_event(A, "return", AT, "recover", 30000, strategy="balanced")
        self.assertEqual((book.principal, book.unassigned(A), book.cash(A)),
                         (170000, 200000, 370000))

    def test_other_strategy_and_unapproved_gains_cannot_fund_buys(self):
        book = self.book
        book.cash_event(A, "interest", AT, "interest", 10000)
        for strategy, amount in (("research", 1), ("balanced", 200001)):
            with self.assertRaises(ValueError):
                book.fill(A, "over", AT, "buy", "X", strategy, 1, amount)
        book.fill(A, "buy", AT, "buy", "X", "balanced", 1, 200000)
        book.fill(A, "sell", AT, "sell", "X", "balanced", 1, 210000)
        with self.assertRaises(ValueError):
            book.fill(A, "again", AT, "buy", "X", "balanced", 1, 210000)
        self.assertEqual(book.principal, 200000)
        self.assertEqual(book.cash(A), 520000)

    def test_same_id_replay_is_a_noop_and_conflict_invalidates_plan(self):
        book = self.book
        args = (A, "fill", AT, "buy", "X", "balanced", 2, 10000)
        self.assertTrue(book.fill(*args))
        self.assertTrue(book.reconcile(A, 480000, {"X": 2}))
        plan = book.preview(POLICY)
        self.assertFalse(book.fill(*args))
        with self.assertRaises(ValueError):
            book.fill(*args, fee=1)
        with self.assertRaises(ValueError):
            book.close(plan, approve=False)
        self.assertEqual((len(book.entries), book.cash(A)), (3, 480000))

    def test_partial_fills_preserve_exact_average_and_deferred_costs(self):
        book = self.book
        book.fill(A, "first", AT, "buy", "X", "balanced", 2, 10000, fee=100)
        book.fill(A, "second", AT, "buy", "X", "balanced", 1, 11000, fee=1)
        book.fill(A, "part", AT, "sell", "X", "balanced", 1, 12000, fee=10, tax=15)
        pos = book.position(A, "X", "balanced")
        self.assertEqual(pos.average_price, Fraction(31000, 3))
        self.assertEqual(pos.deferred_costs, Fraction(202, 3))
        self.assertEqual(pos.realized_net, Fraction(5000 - 101, 3) - 25)
        self.assertEqual(pos.trading_net(12000), 5000 - 126)
        book.fill(A, "end", AT, "sell", "X", "balanced", 2, 12000, tax=30)
        pos = book.position(A, "X", "balanced")
        self.assertEqual((pos.quantity, pos.average_price, pos.deferred_costs), (0, 0, 0))
        self.assertEqual(pos.realized_net, 5000 - 156)
        self.assertEqual(book.cash(A), 500000 + pos.realized_net)

    def test_cost_confirmation_keeps_original_and_applies_only_delta(self):
        book = self.book
        book.fill(A, "first", AT, "buy", "X", "balanced", 2, 10000, fee=101)
        book.fill(A, "part", AT, "sell", "X", "balanced", 1, 11000)
        self.assertTrue(book.confirm_costs(A, "adjust", AT, "first", fee=103, tax=0))
        for event in ("adjust", "repeat"):
            self.assertFalse(book.confirm_costs(A, event, AT, "first", fee=103, tax=0))
        self.assertEqual(book.cash(A), 490897)
        self.assertEqual(book.entries[2].fee, 101)
        self.assertEqual((book.entries[-1].amount, book.entries[-1].reference), (2, "first"))
        self.assertEqual(book.position(A, "X", "balanced").realized_net, Fraction(1897, 2))
        self.assertTrue(book.reconcile(A, 490897, {"X": 1}))
        with self.assertRaises(ValueError):
            book.confirm_costs(A, "conflict", AT, "first", fee=105, tax=0)
        with self.assertRaises(ValueError):
            book.preview(POLICY)

    def test_separate_strategies_and_costs_do_not_change_each_others_basis(self):
        book = self.book
        for name, quantity, price in (("balanced", 10, 10000), ("swing", 5, 12000),
                                      ("research", 5, 13000)):
            if name != "balanced":
                book.cash_event(A, "add-" + name, AT, "allocate", 70000, strategy=name)
            book.fill(A, name, AT, "buy", "X", name, quantity, price)
        book.fill(A, "sell", AT, "sell", "X", "research", 5, 12500)
        first, second, third = [book.position(A, "X", s) for s in ("balanced", "swing", "research")]
        self.assertEqual((first.average_price, second.average_price), (10000, 12000))
        self.assertEqual(first.unrealized(12500) + second.unrealized(12500), 27500)
        self.assertEqual(third.realized_net, -2500)
        with self.assertRaises(ValueError):
            book.fill(A, "oversell", AT, "sell", "X", "research", 1, 12500)

    def test_manual_partial_sale_and_closure_require_matching_account(self):
        book = self.book
        book.cash_event(A, "manual", AT, "deposit", 10000, manual=True)
        book.fill(A, "auto", AT, "buy", "X", "balanced", 5, 1000)
        for name, quantity in (("balanced", 3), ("other", 2)):
            book.fill(A, name, AT, "buy", "X", name, quantity, 1000, manual=True)
        self.assertTrue(book.reconcile(A, 500000, {"X": 10}))
        self.assertEqual(book.quantities(A, automatic_only=True), {"X": 5})
        book.fill(A, "partial", AT, "sell", "X", "balanced", 1, 1100, manual=True)
        self.assertTrue(book.reconcile(A, 501100, {"X": 9}))
        self.assertFalse(book.manual_closures)
        book.fill(A, "end", AT, "sell", "X", "balanced", 2, 1100, manual=True)
        for cash, qty, pending in ((None, None, False), (503300, {"X": 6}, False),
                                   (503300, {"X": 7}, True)):
            self.assertFalse(book.reconcile(A, cash, qty, pending=pending))
            with self.assertRaises(ValueError):
                book.quantities(A, automatic_only=True)
            self.assertFalse(book.manual_closures)
        self.assertTrue(book.reconcile(A, 503300, {"X": 7}))
        self.assertEqual(book.manual_closures, {(A, "X", "balanced")})
        self.assertEqual(book.preview(POLICY).realized_net, 0)
        with self.assertRaises(ValueError):
            book.fill(A, "reuse", AT, "buy", "X", "balanced", 1, 1000, manual=True)
        book.fill(A, "new", AT, "buy", "X", "fresh", 1, 1000, manual=True)
        self.assertEqual(book.manual_closures, {(A, "X", "balanced")})

    def test_reject_unknowns_invalid_time_and_boolean_amounts(self):
        for when in (AT.replace(tzinfo=None), AT - timedelta(seconds=1), AT + timedelta(days=31)):
            with self.assertRaises(ValueError):
                self.book.cash_event(A, "time", when, "interest", 1)
        for value in (True, 0, -1, 1.0):
            with self.assertRaises(ValueError):
                self.book.fill(A, "bad", AT, "buy", "X", "balanced", value, 1000)
        for kind in ("unknown", "transfer"):
            with self.assertRaises(ValueError):
                self.book.cash_event(A, "unknown", AT, kind, 1000)
        self.assertEqual(self.book.cash(A), 500000)

    def test_apportionment_matches_total_and_is_independent_of_order(self):
        self.assertEqual(allocate_won(101, {"b": 1, "a": 1}), {"a": 51, "b": 50})
        self.assertEqual(allocate_won(101, {"a": 2, "b": 1}), {"a": 67, "b": 34})
        for bad in ({}, {"a": 0}, {"a": True}, {"a": -1}):
            with self.assertRaises(ValueError):
                allocate_won(101, bad)
