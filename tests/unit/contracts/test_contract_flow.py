"""T01 공개 계약 통합 시험. 모든 응답은 메모리에서 만든 가상 입력이다."""

import unittest
from datetime import datetime, timedelta, timezone

from backend import contracts


class ContractFlowTests(unittest.TestCase):
    def setUp(self):
        self.a = contracts.AccountScope("paper", "demo-a", "A")
        self.b = contracts.AccountScope("paper", "demo-b", "A")
        self.request = (self.a, self.b)
        self.now = datetime(2026, 12, 28, 9, tzinfo=timezone(timedelta(hours=9)))

    def test_only_the_current_complete_round_has_a_total(self):
        zero = contracts.BalanceSnapshot(self.a, "ok", self.now, 0)
        at_utc = self.now.astimezone(timezone.utc)
        other = contracts.BalanceSnapshot(self.b, "ok", at_utc, 300)
        first = contracts.BalanceSummary(self.request, [other, zero])
        self.assertTrue(first.complete)
        self.assertEqual(first.total_krw, 300)
        self.assertEqual(first.reasons, ())

        later = self.now + timedelta(minutes=1)
        current_zero = contracts.BalanceSnapshot(self.a, "ok", later, 0)
        for status, code in (
            ("missing", "missing"),
            ("partial", "incomplete"),
            ("unavailable", "timeout"),
        ):
            with self.subTest(status=status):
                responses = [current_zero]
                if status != "missing":
                    responses.append(
                        contracts.BalanceSnapshot(self.b, status, later, error_code=code)
                    )
                current = contracts.BalanceSummary(self.request, responses)
                self.assertFalse(current.complete)
                self.assertIsNone(current.total_krw)
                self.assertEqual(current.reasons, ((self.b, code),))
                self.assertIs(contracts.orders_enabled, False)

        recovered = contracts.BalanceSnapshot(self.b, "ok", later, 0)
        final = contracts.BalanceSummary(self.request, [current_zero, recovered])
        self.assertTrue(final.complete)
        self.assertEqual(final.total_krw, 0)
        self.assertEqual(final.reasons, ())
        self.assertEqual(first.total_krw, 300)
        self.assertIs(contracts.orders_enabled, False)

    def test_each_environment_sums_its_own_accounts_without_enabling_orders(self):
        for environment, broker in (
            ("paper", "demo-a"),
            ("live", "demo-a"),
            ("simulation", "simulation"),
        ):
            with self.subTest(environment=environment):
                a = contracts.AccountScope(environment, broker, "A")
                b = contracts.AccountScope(environment, broker, "B")
                responses = [
                    contracts.BalanceSnapshot(b, "ok", self.now, 300),
                    contracts.BalanceSnapshot(a, "ok", self.now, 200),
                ]
                result = contracts.BalanceSummary([a, b], responses)
                self.assertTrue(result.complete)
                self.assertEqual(result.total_krw, 500)
                self.assertIs(contracts.orders_enabled, False)

    def test_same_account_id_cannot_replace_a_missing_response(self):
        zero = contracts.BalanceSnapshot(self.a, "ok", self.now, 0)
        for substitute in (
            self.a,
            contracts.AccountScope("paper", "demo-c", "A"),
            contracts.AccountScope("live", "demo-b", "A"),
            contracts.AccountScope("simulation", "simulation", "A"),
        ):
            with self.subTest(substitute=substitute):
                extra = contracts.BalanceSnapshot(substitute, "ok", self.now, 300)
                with self.assertRaises(ValueError):
                    contracts.BalanceSummary(self.request, [zero, extra])
                self.assertIs(contracts.orders_enabled, False)
