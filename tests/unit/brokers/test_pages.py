"""API-002 T01·T03. 증권사 연결과 인증정보 없이 연속 응답만 대조한다."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta, timezone
import unittest

from backend.brokers import BalancePage, normalize_pages, query_balances
from backend.contracts import AccountScope


AT = datetime(2026, 12, 28, tzinfo=UTC)
KIS = AccountScope("paper", "kis", "a")
NH = AccountScope("paper", "nh", "a")


def page(scope=KIS, number=1, *, at=AT, round_id="r", amount="300", **headers):
    if scope.broker_id == "kis":
        payload = {"output2": [{"tot_evlu_amt": amount, "dnca_tot_amt": "100"}]}
    else:
        payload = {"Output_0": {"tot_aet_amt": amount, "dca": "100"}}
    return BalancePage(scope, round_id, number, at, success=True, payload=payload, **headers)


class BalancePageTests(unittest.TestCase):
    def test_same_account_id_and_repeated_totals_count_once(self):
        kis = normalize_pages([page(amount=0, tr_cont="F"), page(KIS, 2, amount="0", tr_cont="D")])
        nh = normalize_pages((
            page(NH, cts_flag="Y", cts="next"),
            page(NH, 2, at=AT + timedelta(seconds=1), cts_flag="N", cts=""),
        ))
        self.assertEqual(kis.snapshot.balance_krw, 0)
        self.assertEqual(nh.snapshot.observed_at, AT + timedelta(seconds=1))
        self.assertEqual(query_balances([KIS, NH], [nh, kis]).total_krw, 300)

    def test_incomplete_chain_keeps_total_unknown(self):
        for first in (page(tr_cont="M"), page(tr_cont="F"), page(NH, cts_flag="Y", cts="next")):
            result = normalize_pages([first])
            self.assertEqual(result.snapshot.error_code, "incomplete")
            self.assertIsNone(result.snapshot.balance_krw)
            self.assertIsNone(query_balances([first.scope], [result]).total_krw)

    def test_timeout_and_error_hide_prior_amount(self):
        for timeout, code in ((True, "timeout"), (False, "query_failed")):
            failed = BalancePage(KIS, "r", 2, AT, success=False, timeout=timeout)
            reply = normalize_pages([page(tr_cont="M"), failed])
            self.assertEqual(reply.snapshot.error_code, code)
            self.assertIsNone(reply.snapshot.balance_krw)

    def test_business_success_must_be_explicit(self):
        payload = {"rsp_cd": "0", "Output_0": {"tot_aet_amt": "0"}}
        with self.assertRaises(TypeError):
            BalancePage(NH, "r", 1, AT, payload=payload, cts_flag="N")
        denied = BalancePage(NH, "r", 1, AT, success=False, payload=payload, cts_flag="N")
        self.assertEqual(normalize_pages([denied]).snapshot.error_code, "query_failed")
        for success, timeout in ((True, True), (1, False), ("ok", False), (False, 0)):
            with self.assertRaises(ValueError):
                BalancePage(NH, "r", 1, AT, timeout=timeout, success=success)

    def test_ambiguous_headers_and_payloads_do_not_confirm_totals(self):
        mixed = {"output2": [{"tot_evlu_amt": "0"}], "Output_0": {"tot_aet_amt": "0"}}
        for item in (
            page(), page(tr_cont="X"), page(tr_cont="E", cts_flag="N"),
            page(NH, tr_cont="E"), page(NH, cts_flag="N", cts="leftover"),
            page(NH, cts_flag="Y"), page(NH, cts_flag="Y", cts=" "),
            page(NH, cts_flag="X"), page(amount=True, tr_cont="D"),
            BalancePage(KIS, "r", 1, AT, success=True, tr_cont="E", payload=mixed),
        ):
            snapshot = normalize_pages([item]).snapshot
            self.assertEqual(snapshot.error_code, "query_failed")
            self.assertIsNone(snapshot.balance_krw)

    def test_changed_amount_between_pages_is_not_chosen_or_summed(self):
        reply = normalize_pages([page(tr_cont="M"), page(KIS, 2, amount="301", tr_cont="E")])
        self.assertEqual(reply.snapshot.error_code, "query_failed")
        self.assertIsNone(reply.snapshot.balance_krw)

    def test_round_account_environment_and_broker_must_match(self):
        for other in (
            page(KIS, 2, round_id="other", tr_cont="D"),
            page(AccountScope("paper", "kis", "b"), 2, tr_cont="D"),
            page(AccountScope("live", "kis", "a"), 2, tr_cont="D"),
            page(NH, 2, cts_flag="N"),
        ):
            with self.assertRaises(ValueError):
                normalize_pages([page(tr_cont="M"), other])
        with self.assertRaises(ValueError):
            page(AccountScope("paper", "kb", "a"), cts_flag="N")

    def test_missing_duplicate_reordered_and_trailing_pages_are_rejected(self):
        first = page(tr_cont="M")
        second = page(KIS, 2, tr_cont="D")
        for pages in (
            [], [second], [first, first], [second, first], [first, page(KIS, 3, tr_cont="E")],
            [page(tr_cont="D"), second], [first, page(KIS, 2, at=AT-timedelta(seconds=1), tr_cont="D")],
            [page(NH, cts_flag="Y", cts="x"), page(NH, 2, cts_flag="Y", cts="x")],
        ):
            with self.assertRaises(ValueError):
                normalize_pages(pages)
        with self.assertRaises(TypeError):
            normalize_pages([None])

    def test_metadata_and_time_validation(self):
        for fields in (dict(number=True), dict(number=0), dict(round_id=" "), dict(at=AT.replace(tzinfo=None))):
            with self.assertRaises(ValueError):
                page(tr_cont="E", **fields)
        at = AT.astimezone(timezone(timedelta(hours=9)))
        final = page(KIS, 2, tr_cont="E", at=at)
        self.assertEqual(normalize_pages([page(tr_cont="M"), final]).snapshot.observed_at, AT)

    def test_mutations_and_extra_fields_cannot_reach_result(self):
        payload = {"Output_0": {"tot_aet_amt": "300"}, "unrelated": "omit-this"}
        p = BalancePage(NH, "r", 1, AT, success=True, payload=payload,
                        cts_flag="Y", cts="omit-this-cursor")
        payload["Output_0"].clear()
        result = normalize_pages([p, page(NH, 2, cts_flag="N")])
        self.assertEqual(result.snapshot.balance_krw, 300)
        self.assertNotIn("omit-this", repr((p, asdict(p), result)))
