"""API-001 · T01 가상 조회의 대조, 실패 분리, 원문 비노출."""

import unittest
from datetime import datetime, timezone

from backend.brokers import VirtualReply, query_balances
from backend.contracts import AccountScope, orders_enabled


AT = datetime(2026, 12, 28, 1, tzinfo=timezone.utc)
KIS = AccountScope("paper", "kis", "A")
NH = AccountScope("paper", "nh", "A")


def kis_payload(value):
    return {"output2": [{"tot_evlu_amt": value, "dnca_tot_amt": "10"}]}


def nh_payload(value):
    return {"Output_0": {"tot_aet_amt": value, "dca": "20"}}


class VirtualBalanceTests(unittest.TestCase):
    def test_two_brokers_keep_zero_and_use_total_without_adding_cash(self):
        zero = VirtualReply(KIS, AT, "ok", kis_payload("0"))
        other = VirtualReply(NH, AT, "ok", nh_payload(300))
        result = query_balances([KIS, NH], [other, zero])
        self.assertEqual(zero.snapshot.balance_krw, 0)
        self.assertEqual(other.snapshot.observed_at, AT)
        self.assertEqual(result.total_krw, 300)
        self.assertTrue(result.complete)
        self.assertIs(orders_enabled, False)

    def test_same_broker_distinct_accounts_and_missing_on_next_round(self):
        sibling = AccountScope("live", "kis", "B")
        first = AccountScope("live", "kis", "A")
        a = VirtualReply(first, AT, "ok", kis_payload(200))
        b = VirtualReply(sibling, AT, "ok", kis_payload("00300"))
        self.assertEqual(query_balances([first, sibling], [a, b]).total_krw, 500)
        result = query_balances([first, sibling], [b])
        self.assertIsNone(result.total_krw)
        self.assertEqual(result.reasons, ((first, "missing"),))
        self.assertIs(orders_enabled, False)

    def test_failure_timeout_and_incomplete_pages_override_visible_amount(self):
        zero = VirtualReply(KIS, AT, "ok", kis_payload("0"))
        for outcome, status, code in (
            ("failed", "unavailable", "query_failed"),
            ("timeout", "unavailable", "timeout"),
            ("partial", "partial", "incomplete"),
        ):
            with self.subTest(outcome=outcome):
                payload = {**nh_payload("300"), "rsp_cd": "00000"}
                other = VirtualReply(NH, AT, outcome, payload)
                result = query_balances([KIS, NH], [zero, other])
                self.assertEqual(other.snapshot.status, status)
                self.assertIsNone(other.snapshot.balance_krw)
                self.assertFalse(result.complete)
                self.assertIsNone(result.total_krw)
                self.assertEqual(result.reasons, ((NH, code),))

    def test_malformed_missing_or_wrong_broker_fields_never_imply_zero(self):
        for scope, payload in (
            (NH, kis_payload("300")),
            (KIS, nh_payload("300")),
            (NH, {"rsp_cd": "00000"}),
            (NH, {"Output_0": {"dca": "0"}}),
            (NH, {"Output_0": []}),
            (KIS, {"output2": []}),
            (KIS, {"output2": [{"tot_evlu_amt": 20}, {"tot_evlu_amt": 30}]}),
            (KIS, {"output2": [None]}),
            (KIS, None),
        ):
            with self.subTest(scope=scope, payload=payload):
                reply = VirtualReply(scope, AT, "ok", payload)
                result = query_balances([scope], [reply])
                self.assertIsNone(result.total_krw)
                self.assertEqual(result.reasons, ((scope, "query_failed"),))

    def test_mixed_summaries_fail_for_both_brokers(self):
        for payload in (
            {**kis_payload("200"), **nh_payload("300")},
            {**kis_payload("0"), "Output_0": None},
            {**nh_payload("0"), "output2": []},
        ):
            with self.subTest(payload=payload):
                replies = [VirtualReply(scope, AT, "ok", payload) for scope in (KIS, NH)]
                result = query_balances([KIS, NH], replies)
                self.assertFalse(result.complete)
                self.assertIsNone(result.total_krw)
                self.assertEqual(result.reasons, ((KIS, "query_failed"), (NH, "query_failed")))

    def test_invalid_amounts_never_round_or_coerce(self):
        for scope, make_payload in ((KIS, kis_payload), (NH, nh_payload)):
            for value in (True, False, 0.0, -1, "-1", "+1", "1.0", "1,000", "1_0",
                          "１", " 0", "0\n", "", None):
                with self.subTest(scope=scope, value=value):
                    reply = VirtualReply(scope, AT, "ok", make_payload(value))
                    self.assertEqual(reply.snapshot.error_code, "query_failed")
                    self.assertIsNone(reply.snapshot.balance_krw)

    def test_rejects_ambiguous_requests_and_unexpected_responses(self):
        live = AccountScope("live", "kis", "A")
        other = AccountScope("paper", "kis", "B")
        reply = VirtualReply(KIS, AT, "ok", kis_payload(300))
        failure = VirtualReply(KIS, AT, "failed")
        for scopes, replies in (
            ([], []), ([KIS, KIS], []), ([KIS, live], []),
            ([live], [reply]), ([NH], [reply]), ([other], [failure]),
            ([KIS, NH], [reply, failure]), ([KIS], [reply, reply]),
            ([AccountScope("paper", "kb", "A")], []),
            ([AccountScope("simulation", "simulation", "A")], []),
        ):
            with self.subTest(scopes=scopes, replies=replies), self.assertRaises(ValueError):
                query_balances(scopes, replies)

    def test_rejects_unknown_outcome_naive_time_and_invalid_containers(self):
        with self.assertRaises(ValueError):
            VirtualReply(NH, AT.replace(tzinfo=None), "timeout")
        with self.assertRaises(ValueError):
            VirtualReply(NH, AT, "00000", nh_payload(300))
        for invalid in (None, "", {}, [None], [NH]):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                query_balances([NH], invalid)

    def test_only_normalized_snapshot_survives(self):
        marker = "synthetic-message"
        payload = {**nh_payload("300"), "rsp_msg": marker}
        reply = VirtualReply(NH, AT, "ok", payload)
        payload["Output_0"]["tot_aet_amt"] = 0
        result = query_balances([NH], [reply])
        self.assertEqual(result.total_krw, 300)
        self.assertNotIn(marker, repr((reply, result)))
        with self.assertRaises(ValueError) as err:
            VirtualReply(NH, AT, marker, payload)
        self.assertNotIn(marker, str(err.exception))
