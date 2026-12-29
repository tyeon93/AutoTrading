"""T06 · 월간 손익, 배분 상한, 승인과 중복 방지. 비율과 상한은 시험값이다."""

import unittest
from dataclasses import replace
from datetime import datetime, timezone
from fractions import Fraction

from backend.contracts import AccountScope
from backend.portfolio import AllocationPolicy, Ledger


A = AccountScope("paper", "kis", "a")
B = AccountScope("paper", "nh", "b")
JAN = datetime(2026, 1, 1, tzinfo=timezone.utc)
POLICY = AllocationPolicy(80, 10, 10, 100000, 100000)


def funded(*scopes):
    ledger = Ledger(scopes, "2026-01")
    for scope in scopes:
        ledger.cash_event(scope, "in", JAN, "deposit", 5000000)
        ledger.cash_event(scope, "approval", JAN, "allocate", 5000000, strategy="balanced")
    return ledger


class SettlementTests(unittest.TestCase):
    def test_explicit_operating_spend_reopens_room_without_drawing_reserve(self):
        book = funded(A)
        policy = AllocationPolicy(80, 10, 10, 10000, 10000)
        book.cash_event(A, "income", JAN, "interest", 100000)
        self.assertTrue(book.reconcile(A, 5100000, {}))
        book.close(book.preview(policy), approve=True, risk_ok=True, available_krw=100000)
        self.assertEqual((book.operating, book.reserve), (10000, 10000))
        feb = JAN.replace(month=2)
        book.cash_event(A, "general", feb, "expense", 1000)
        self.assertEqual((book.operating, book.reserve), (10000, 10000))
        args = (A, "spent", feb, "operating_expense", 3000)
        self.assertTrue(book.cash_event(*args))
        self.assertFalse(book.cash_event(*args))
        with self.assertRaises(ValueError):
            book.cash_event(A, "overspend", feb, "operating_expense", 7001)
        self.assertEqual((book.operating, book.reserve, book.cash(A)), (7000, 10000, 5096000))
        book.cash_event(A, "feb-income", feb, "interest", 54000)
        self.assertTrue(book.reconcile(A, 5150000, {}))
        plan = book.preview(policy)
        self.assertEqual((plan.realized_net, plan.operating, plan.reserve), (50000, 3000, 0))
        book.close(plan, approve=True, risk_ok=True, available_krw=50000)
        self.assertEqual((book.operating, book.reserve, book.carry), (10000, 10000, 7000))

    def test_malformed_notices_invalidate_reconciliation_and_approval(self):
        book = funded(A)
        fill = (A, "fill", JAN, "buy", "ABC", "balanced", 1, 200)
        book.fill(*fill)
        book.cash_event(A, "income", JAN, "interest", 50000)
        book.confirm_costs(A, "confirm", JAN, "fill", fee=0, tax=0)
        original = book.entries
        for kind, notice in (
            ("fee", lambda: book.fill(*fill, fee=-1)),
            ("tax", lambda: book.fill(*fill, tax=False)),
            ("confirmation", lambda: book.confirm_costs(A, "confirm", JAN, "fill", fee=-10, tax=0)),
            ("amount", lambda: book.cash_event(A, "income", JAN, "interest", 0)),
            ("timestamp", lambda: book.cash_event(A, "income", JAN.replace(tzinfo=None),
                                                   "interest", 50000)),
            ("unknown", lambda: book.cash_event(A, "bad", JAN, "bad", 200)),
        ):
            with self.subTest(kind=kind):
                self.assertTrue(book.reconcile(A, 5049800, {"ABC": 1}))
                plan = book.preview(POLICY)
                with self.assertRaises(ValueError):
                    notice()
                with self.assertRaises(ValueError):
                    book.close(plan, approve=True, risk_ok=True, available_krw=50000)
                with self.assertRaises(ValueError):
                    book.preview(POLICY)
                with self.assertRaises(ValueError):
                    book.quantities(A, automatic_only=True)
                self.assertEqual(book.entries, original)
        self.assertTrue(book.reconcile(A, 5049800, {"ABC": 1}))
        plan = book.preview(POLICY)
        self.assertFalse(book.fill(*fill))
        self.assertFalse(book.cash_event(A, "income", JAN, "interest", 50000))
        self.assertFalse(book.confirm_costs(A, "confirm", JAN, "fill", fee=0, tax=0))
        result = book.close(plan, approve=True, risk_ok=True, available_krw=50000)
        self.assertEqual(result.allocated, 50000)

    def test_monthly_gain_precedes_reinvestment_and_pending_amounts_are_not_counted_twice(self):
        book = funded(A)
        for day, gain in ((1, 200000), (8, -150000), (15, 100000), (22, -50000)):
            book.cash_event(A, str(day), JAN.replace(day=day),
                            "interest" if gain > 0 else "expense", abs(gain))
        self.assertTrue(book.reconcile(A, 5100000, {}))
        plan = book.preview(POLICY)
        self.assertEqual((plan.realized_net, book.principal), (100000, 5000000))
        book.close(plan, approve=True, risk_ok=True, available_krw=100000)
        self.assertEqual((book.principal, book.cash(A), book.carry), (5080000, 5100000, 0))
        with self.assertRaises(ValueError):
            book.close(plan, approve=True, risk_ok=True, available_krw=100000)
        self.assertTrue(book.reconcile(A, 5100000, {}))
        self.assertEqual(book.preview(POLICY).allocated, 0)
        self.assertEqual(len(book.settlements), 1)

    def test_loss_and_profit_carry_across_months(self):
        book = funded(A)
        for month, gain, balance, expected in (
            (1, -300000, 4700000, -300000),
            (2, 200000, 4900000, -100000),
            (3, 250000, 5150000, 0),
        ):
            book.cash_event(A, str(month), JAN.replace(month=month),
                            "interest" if gain > 0 else "expense", abs(gain))
            self.assertTrue(book.reconcile(A, balance, {}))
            plan = book.preview(POLICY)
            self.assertEqual(plan.realized_net, gain)
            self.assertEqual(plan.allocated, 150000 if month == 3 else 0)
            book.close(plan, approve=month == 3, risk_ok=True, available_krw=150000)
            self.assertEqual(book.carry, expected)
        self.assertEqual(book.principal, 5120000)

    def test_deferred_surplus_offsets_new_loss_before_next_review(self):
        book = funded(A)
        book.cash_event(A, "income", JAN, "interest", 150000)
        self.assertTrue(book.reconcile(A, 5150000, {}))
        old = book.preview(POLICY)
        held = book.close(old, approve=False)
        self.assertEqual((held.carry, held.allocated), (150000, 0))
        book.cash_event(A, "expense", JAN.replace(month=2), "expense", 50000)
        self.assertTrue(book.reconcile(A, 5100000, {}))
        plan = book.preview(POLICY)
        self.assertEqual(plan.allocated, 100000)
        with self.assertRaises(ValueError):
            book.close(old, approve=True, risk_ok=True, available_krw=150000)

    def test_account_and_strategy_views_are_not_additive(self):
        book = funded(A, B)
        book.cash_event(A, "right", JAN, "dividend", 300000, strategy="balanced")
        book.cash_event(B, "in2", JAN, "deposit", 300000)
        book.cash_event(B, "allocation", JAN, "allocate", 300000, strategy="research")
        book.fill(B, "buy", JAN, "buy", "X", "research", 100, 3000)
        book.fill(B, "sell", JAN, "sell", "X", "research", 100, 1000)
        self.assertTrue(book.reconcile(A, 5300000, {}))
        with self.assertRaises(ValueError):
            book.preview(POLICY)
        self.assertTrue(book.reconcile(B, 5100000, {}))
        plan = book.preview(POLICY)
        self.assertEqual(dict(plan.by_account), {A: 300000, B: -200000})
        self.assertEqual(dict(plan.by_strategy), {"balanced": 300000, "research": -200000})
        self.assertEqual(plan.realized_net, 100000)

    def test_extra_allocation_needs_separate_approval_and_lower_cap_preserves_balances(self):
        for extra in (False, True):
            book = funded(A)
            book.cash_event(A, "income", JAN, "interest", 100000)
            self.assertTrue(book.reconcile(A, 5100000, {}))
            plan = book.preview(AllocationPolicy(80, 10, 10, 3000, 0))
            self.assertEqual((plan.reinvest, plan.operating, plan.reserve, plan.carry),
                             (80000, 3000, 0, 17000))
            book.close(plan, approve=True, risk_ok=True, available_krw=100000,
                       approve_excess=extra)
            self.assertEqual(book.principal, 5097000 if extra else 5080000)
            self.assertEqual(book.carry, 0 if extra else 17000)
            self.assertTrue(book.reconcile(A, 5100000, {}))
            reduced = book.preview(AllocationPolicy(80, 10, 10, 1000, 0))
            self.assertEqual((reduced.operating, book.operating, book.reserve), (0, 3000, 0))

    def test_approval_requires_exact_current_plan_and_verified_inputs(self):
        book = funded(A)
        book.cash_event(A, "income", JAN, "interest", 100000)
        self.assertTrue(book.reconcile(A, 5100000, {}))
        old = book.preview(POLICY)
        plan = book.preview(POLICY)
        for stale in (old, replace(plan), replace(plan, reinvest=1)):
            with self.assertRaises(ValueError):
                book.close(stale, approve=True, risk_ok=True, available_krw=100000)
        for risk, amount in ((False, 100000), (1, 100000), (True, None), (True, 99999)):
            with self.assertRaises(ValueError):
                book.close(plan, approve=True, risk_ok=risk, available_krw=amount)
        with self.assertRaises(ValueError):
            book.close(plan, approve=False, approve_excess=True)
        self.assertFalse(book.reconcile(A, None, None))
        with self.assertRaises(ValueError):
            book.close(plan, approve=True, risk_ok=True, available_krw=100000)
        self.assertFalse(book.settlements)
        self.assertEqual(book.principal, 5000000)

    def test_realized_pnl_includes_costs_once_and_preserves_dividend_attribution(self):
        book = funded(A)
        book.fill(A, "buy", JAN, "buy", "X", "balanced", 10, 10000, fee=200)
        book.fill(A, "sell", JAN, "sell", "X", "balanced", 10, 12500, fee=100, tax=200)
        book.cash_event(A, "right", JAN, "dividend", 1000, strategy="balanced")
        book.cash_event(A, "interest", JAN, "interest", 100)
        book.cash_event(A, "expense", JAN, "expense", 300)
        self.assertTrue(book.reconcile(A, 5025300, {}))
        plan = book.preview(AllocationPolicy(80, 10, 10, 2000, 10000))
        self.assertEqual(dict(plan.by_strategy), {"balanced": 25500, None: -200})
        self.assertEqual((plan.realized_net, plan.operating), (25300, 2000))

    def test_fractional_won_and_late_fee_difference_cross_month_boundary_once(self):
        book = funded(A)
        book.fill(A, "buy", JAN, "buy", "X", "balanced", 2, 10000, fee=101)
        book.fill(A, "part", JAN, "sell", "X", "balanced", 1, 11000)
        self.assertTrue(book.reconcile(A, 4990899, {"X": 1}))
        plan = book.preview(POLICY)
        self.assertEqual(plan.realized_net, Fraction(1899, 2))
        book.close(plan, approve=False)
        feb = JAN.replace(month=2)
        book.confirm_costs(A, "confirmed", feb, "buy", fee=103, tax=0)
        book.fill(A, "end", feb, "sell", "X", "balanced", 1, 11000)
        self.assertTrue(book.reconcile(A, 5001897, {}))
        plan = book.preview(POLICY)
        self.assertEqual(plan.realized_net + plan.previous, 1897)
        self.assertFalse(book.fill(A, "part", JAN, "sell", "X", "balanced", 1, 11000))
        self.assertEqual(book.close(plan, approve=False).carry, 1897)

    def test_investment_basis_requires_reconciliation_and_is_limited_by_nav(self):
        book = funded(A)
        book.cash_event(A, "income", JAN, "interest", 1000000)
        self.assertIsNone(book.investment_basis(6000000))
        self.assertTrue(book.reconcile(A, 6000000, {}))
        self.assertIsNone(book.investment_basis(None))
        self.assertEqual(book.investment_basis(6000000), 5000000)
        book.close(book.preview(POLICY), approve=True, risk_ok=True, available_krw=1000000)
        self.assertTrue(book.reconcile(A, 6000000, {}))
        self.assertEqual(book.investment_basis(5800000), 5800000)
        self.assertEqual(book.investment_basis(4500000), 4500000)
        self.assertEqual(book.investment_basis(-1), 0)
        self.assertEqual(book.reserve + book.operating, 200000)
