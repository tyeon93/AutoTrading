"""T01 · 외부 연결 없는 계좌 범위, 잔고 응답과 집계 검증."""

import unittest
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone, tzinfo

from backend.contracts import AccountScope, BalanceSnapshot, BalanceSummary, orders_enabled


AT = datetime(2026, 12, 28, 1, tzinfo=timezone.utc)
A = AccountScope("paper", "demo-a", "A")
B = AccountScope("paper", "demo-b", "A")
LIVE = AccountScope("live", "demo-a", "A")
SIM = AccountScope("simulation", "simulation", "A")


class AccountScopeTests(unittest.TestCase):
    def test_full_scope_is_the_key(self):
        sibling = AccountScope("paper", "demo-a", "B")
        self.assertEqual(len({A, B, LIVE, SIM, sibling}), 5)
        self.assertEqual(A, AccountScope("paper", "demo-a", "A"))

    def test_invalid_environment_or_identifier(self):
        for value in (None, 0, "", " ", " A", "A ", "A B", "A\t", "A\u200b", "A\x00"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    AccountScope("paper", value, "A")
                with self.assertRaises(ValueError):
                    AccountScope("paper", "demo-a", value)
        for env in (None, "", "demo", "LIVE", "paper "):
            with self.subTest(env=env), self.assertRaises(ValueError):
                AccountScope(env, "demo-a", "A")

    def test_simulation_connection_is_exclusive(self):
        for env, broker in (
            ("simulation", "demo-a"), ("paper", "simulation"), ("live", "simulation")
        ):
            with self.subTest(env=env), self.assertRaises(ValueError):
                AccountScope(env, broker, "A")

    def test_orders_disabled_by_default(self):
        self.assertIs(orders_enabled, False)


class BalanceSnapshotTests(unittest.TestCase):
    def test_requires_scope_and_known_status(self):
        with self.assertRaises(TypeError):
            BalanceSnapshot("demo-a", "ok", AT, 0)
        for status in ("", "OK", "failed", None):
            with self.subTest(status=status), self.assertRaises((TypeError, ValueError)):
                BalanceSnapshot(A, status, AT, error_code="timeout")

    def test_requires_effective_time_zone(self):
        class NoOffset(tzinfo):
            def utcoffset(self, dt):
                return None

        for instant in (None, AT.isoformat()):
            with self.subTest(instant=instant), self.assertRaises(TypeError):
                BalanceSnapshot(A, "ok", instant, 0)
        for zone in (None, NoOffset(), tzinfo()):
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                BalanceSnapshot(A, "ok", AT.replace(tzinfo=zone), 0)

    def test_ok_requires_nonnegative_integer_and_no_error(self):
        for amount in (None, -1, False, True, 0.0, 300.5, "0"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                BalanceSnapshot(A, "ok", AT, amount)
        for code in ("", "timeout"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                BalanceSnapshot(A, "ok", AT, 0, code)

    def test_incomplete_response_cannot_carry_any_amount(self):
        for status, code in (("partial", "incomplete"), ("unavailable", "timeout")):
            for amount in (0, 300, False):
                with self.subTest(status=status, amount=amount), self.assertRaises(ValueError):
                    BalanceSnapshot(A, status, AT, amount, code)

    def test_error_must_match_status_and_never_echo_input(self):
        for status, wrong_code in (("partial", "timeout"), ("unavailable", "incomplete")):
            for code in (None, "", wrong_code, "missing", "not_a_code", "demo\nmessage"):
                with self.subTest(status=status, code=code):
                    with self.assertRaises(ValueError) as failure:
                        BalanceSnapshot(A, status, AT, error_code=code)
                    if code:
                        self.assertNotIn(code, str(failure.exception))


class BalanceSummaryTests(unittest.TestCase):
    def test_same_account_id_at_different_brokers(self):
        zero = BalanceSnapshot(A, "ok", AT, 0)
        second = BalanceSnapshot(B, "ok", AT, 300)
        result = BalanceSummary([A, B], [zero, second])
        self.assertTrue(result.complete)
        self.assertEqual(result.total_krw, 300)
        self.assertEqual(result.reasons, ())
        self.assertEqual(BalanceSummary([A], [zero]).total_krw, 0)

    def test_all_missing(self):
        result = BalanceSummary([A, B], [])
        self.assertFalse(result.complete)
        self.assertIsNone(result.total_krw)
        self.assertEqual(result.reasons, ((A, "missing"), (B, "missing")))

    def test_collects_all_reasons_in_request_order(self):
        c = AccountScope("paper", "demo-a", "C")
        d = AccountScope("paper", "demo-b", "D")
        result = BalanceSummary([A, B, c, d], [
            BalanceSnapshot(d, "ok", AT, 300),
            BalanceSnapshot(c, "unavailable", AT, error_code="query_failed"),
            BalanceSnapshot(A, "partial", AT, error_code="incomplete"),
        ])
        self.assertFalse(result.complete)
        self.assertIsNone(result.total_krw)
        self.assertEqual(result.reasons, ((A, "incomplete"), (B, "missing"), (c, "query_failed")))

    def test_empty_duplicate_or_mixed_request_even_without_responses(self):
        for scopes in ([], [A, A], [A, LIVE], [SIM, A], [LIVE, SIM]):
            with self.subTest(scopes=scopes), self.assertRaises(ValueError):
                BalanceSummary(scopes, [])

    def test_rejects_duplicates_even_if_status_changes(self):
        ok = BalanceSnapshot(A, "ok", AT, 300)
        failed = BalanceSnapshot(A, "unavailable", AT, error_code="timeout")
        for pair in ((ok, ok), (ok, failed), (failed, ok)):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                BalanceSummary([A, B], pair)

    def test_rejects_unexpected_response(self):
        for other in (B, LIVE, SIM, AccountScope("paper", "demo-a", "B")):
            with self.subTest(other=other), self.assertRaises(ValueError):
                BalanceSummary([A], [BalanceSnapshot(other, "ok", AT, 0)])

    def test_invalid_containers_and_items(self):
        for scopes, responses in (([None], []), ([A], [A]), ({A}, []), ([A], ""), ([A], None)):
            with self.subTest(scopes=scopes, responses=responses), self.assertRaises(TypeError):
                BalanceSummary(scopes, responses)

    def test_inputs_and_results_cannot_change_after_validation(self):
        zero = BalanceSnapshot(A, "ok", AT, 0)
        scopes, responses = [A], [zero]
        result = BalanceSummary(scopes, responses)
        scopes.append(B)
        responses.clear()
        self.assertEqual(result.expected_scopes, (A,))
        self.assertEqual(result.snapshots, (zero,))
        for obj, attr, value in (
            (A, "broker_id", "demo-b"), (zero, "balance_krw", 1), (result, "total_krw", 1)
        ):
            with self.subTest(attr=attr), self.assertRaises(FrozenInstanceError):
                setattr(obj, attr, value)

    def test_computed_results_cannot_be_supplied(self):
        for field, value in (("complete", True), ("total_krw", 0), ("reasons", ())):
            with self.subTest(field=field), self.assertRaises(TypeError):
                BalanceSummary([A], [], **{field: value})
