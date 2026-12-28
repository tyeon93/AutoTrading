"""T02 · 브라우저를 읽지 않고 kr-stock-lab-1 모양의 가상 자료로만 시험한다."""

import unittest
from copy import deepcopy

from backend.contracts import AccountScope
from backend.database import SettingsStore


def account(id_, name, broker=0, mode="모의", key="k", amount=100):
    return dict(id=id_, b=broker, mode=mode, name=name, key=key, amount=amount)


def fixture():
    return dict(
        accounts=[account("a", "계획 A", amount=0), account("b", "계획 B")],
        keys=[dict(id="k", b=0, mode="모의", name="일정", date="2027-01-01",
                   history=["2026-12-28 변경 · 미확인 → 2027-01-01"])],
        ratios=[[60.5, 39.5], [50, 50], [30, 40, 30], [80, 10, 10], [6, 12],
                [15, 20, 12], [30, 40, 30], [10, 10, 10], [15, 15, 10, 25, 20, 15],
                [20, 25, 25, 10, 10, 10], [20, 20, 20, 10, 10, 10, 10]],
        capital=5000, days=30,
    )


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SettingsStore())
        self.data = fixture()

    def test_migration_preserves_plans_and_shared_schedule(self):
        original = deepcopy(self.data)
        saved = self.store.migrate("demo", self.data)
        self.assertEqual(self.data, original)
        self.data["keys"][0]["history"].clear()
        self.data["ratios"][0].clear()
        self.data["accounts"].clear()
        self.assertEqual(saved, self.store.load("demo"))
        self.assertEqual([a.scope for a in saved.accounts],
                         [AccountScope("paper", "kis", id_) for id_ in ("a", "b")])
        self.assertEqual([a.name for a in saved.accounts], ["계획 A", "계획 B"])
        self.assertEqual([a.amount for a in saved.accounts], [0, 100])
        self.assertEqual([a.schedule_id for a in saved.accounts], ["k", "k"])
        self.assertEqual(saved.pending, ())
        self.assertEqual(len(saved.schedules), 1)
        self.assertEqual(saved.schedules[0].history, tuple(original["keys"][0]["history"]))
        self.assertEqual(saved.schedules[0].name, "일정")
        self.assertEqual(saved.schedules[0].date, "2027-01-01")
        self.assertEqual(saved.ratios, tuple(map(tuple, original["ratios"])))
        self.assertEqual((saved.capital, saved.days), (5000, 30))

    def test_same_input_replays_but_changed_or_empty_copy_cannot_replace_it(self):
        saved = self.store.migrate("demo", self.data)
        self.assertEqual(self.store.migrate("demo", deepcopy(self.data)), saved)
        self.data.update(accounts=[], keys=[])
        with self.assertRaises(ValueError):
            self.store.migrate("demo", self.data)
        self.assertEqual(self.store.load("demo"), saved)
        self.assertEqual(self.store.migrate("empty", self.data).accounts, ())

    def test_browser_uuid_and_unknown_expiry_preserve_link(self):
        schedule_id = "00000000-0000-4000-8000-000000000001"
        plan_id = "00000000-0000-4000-8000-000000000002"
        self.data["keys"][0].update(
            id=schedule_id, date="", history=["2026-12-28 변경 · 2027-01-01 → 미확인"]
        )
        self.data["accounts"] = [account(plan_id, "가상 계획", key=schedule_id)]
        saved = self.store.migrate("demo", self.data)
        self.assertEqual(saved.accounts[0].scope.account_id, plan_id)
        self.assertEqual(saved.accounts[0].schedule_id, schedule_id)
        self.assertEqual(saved.schedules[0].date, "")
        self.assertEqual(saved.schedules[0].history, tuple(self.data["keys"][0]["history"]))

    def test_preserves_unicode_aliases_up_to_24_utf16_units(self):
        names = ["Plan\u3000A", "Plan\u00a0A", "👩\u200d💻", "🍀" * 12]
        self.data["accounts"] = [account(f"a{i}", name) for i, name in enumerate(names)]
        self.data["keys"][0]["name"] = "팀\u3000👩\u200d💻"
        self.store.migrate("demo", self.data)
        saved = self.store.load("demo")
        self.assertEqual([a.name for a in saved.accounts], names)
        self.assertEqual(saved.schedules[0].name, self.data["keys"][0]["name"])

    def test_rejects_controls_unpaired_surrogates_and_overlong_aliases(self):
        for name in ("a\x00b", "a\nb", "a\u0085b", "a\u202eb", "a\ud800b", "a\udfffb",
                     "\u200d", "\u3000a", "a\u00a0", "🍀" * 12 + "a"):
            for group in ("accounts", "keys"):
                with self.subTest(name=name, group=group):
                    data = fixture()
                    data[group][0]["name"] = name
                    with self.assertRaisesRegex(ValueError, "관리센터 별칭"):
                        self.store.migrate("demo", data)
                    self.assertIsNone(self.store.load("demo"))

    def test_schedule_name_is_unique_per_environment_and_broker(self):
        first = self.data["keys"][0]
        self.data["keys"].append(dict(first, id="other"))
        with self.assertRaises(ValueError):
            self.store.migrate("demo", self.data)
        self.assertIsNone(self.store.load("demo"))

        self.data["keys"][1]["b"] = 1
        self.data["keys"].append(dict(first, id="live", mode="실전"))
        saved = self.store.migrate("demo", self.data)
        self.assertEqual(len(saved.schedules), 3)
        self.assertEqual(saved.pending, ())

    def test_repeated_schedule_id_and_name_still_hold_link_for_review(self):
        self.data["keys"].append(deepcopy(self.data["keys"][0]))
        saved = self.store.migrate("demo", self.data)
        self.assertEqual([a.pending_reason for a in saved.pending], ["ambiguous", "ambiguous"])
        self.assertTrue(all(a.schedule_id is None for a in saved.accounts))

    def test_unresolved_connections_are_preserved_but_never_attached(self):
        key = self.data["keys"][0]
        self.data["keys"].extend([dict(key, id="dup", name="가"), dict(key, id="dup", name="나")])
        self.data["accounts"] = [
            account("a", "가", key=""), account("b", "나", key="absent"),
            account("c", "다", key="dup"), account("d", "라", mode="실전"),
            account("e", "마", broker=1),
        ]
        saved = self.store.migrate("demo", self.data)
        self.assertEqual(len(saved.schedules), 3)
        self.assertEqual(saved.accounts, saved.pending)
        self.assertTrue(all(a.schedule_id is None for a in saved.pending))
        self.assertEqual([a.requested_schedule_id for a in saved.pending], ["", "absent", "dup", "k", "k"])
        self.assertEqual([a.pending_reason for a in saved.pending],
                         ["unlinked", "missing", "ambiguous", "scope_mismatch", "scope_mismatch"])

    def test_reference_uniqueness_is_scoped_to_broker_environment_and_product(self):
        self.data["accounts"].extend(account("a", "계획 A", b) for b in (1, 2, 3))
        self.data["accounts"].append(account("a", "계획 A", mode="실전"))
        plans = self.store.migrate("demo", self.data).accounts
        self.assertEqual([a.scope.broker_id for a in plans], ["kis", "kis", "nh", "kb", "shinhan", "kis"])
        self.assertEqual(plans[-1].scope.environment, "live")
        register = self.store.register_reference
        for plan in (plans[0], *plans[2:]):
            register(plan.scope, "stock", "demo-ref")
        register(plans[1].scope, "fund", "demo-ref")
        for scope in (plans[0].scope, plans[1].scope, AccountScope("paper", "kis", "other")):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                register(scope, "stock", "demo-ref")
        with self.assertRaises(ValueError):
            register(AccountScope("paper", "kis", "other"), "stock", "unused")

    def test_mid_batch_conflict_rolls_back_and_allows_corrected_retry(self):
        saved = self.store.migrate("first", self.data)
        self.data["accounts"] = [account("new", "새 계획"), account("b", "중복")]
        original = deepcopy(self.data)
        with self.assertRaises(ValueError):
            self.store.migrate("second", self.data)
        self.assertEqual(self.data, original)
        self.assertIsNone(self.store.load("second"))
        self.assertEqual(self.store.load("first"), saved)
        self.data["accounts"].pop()
        self.assertEqual(len(self.store.migrate("second", self.data).accounts), 1)

    def test_replay_and_restore_in_an_independent_memory_database(self):
        saved = self.store.migrate("demo", self.data)
        self.store.register_reference(saved.accounts[0].scope, "stock", "ref")
        with self.store.copy() as backup:
            self.store.migrate("new", dict(self.data, accounts=[]))
            with backup.copy() as restored:
                self.assertEqual(restored.load("demo"), saved)
                self.assertIsNone(restored.load("new"))
                self.assertEqual(restored.migrate("demo", self.data), saved)
                with self.assertRaises(ValueError):
                    restored.register_reference(saved.accounts[1].scope, "stock", "ref")
        self.assertIsNotNone(self.store.load("new"))

    def test_rejects_unexpected_fields_and_malformed_values_without_echo(self):
        for patch in (
            {"days": False}, {"days": 366}, {"capital": 0}, {"unknown": "bad-input"},
            {"keys": [dict(self.data["keys"][0], date="2026-02-29")]},
            {"keys": [dict(self.data["keys"][0], history=["bad-input"])]},
            {"keys": [dict(self.data["keys"][0], token="bad-input")]},
            {"accounts": [dict(self.data["accounts"][0], secret="bad-input")]},
            {"accounts": [account("a", "가", broker=-1)]},
            {"accounts": [account("a", "가", broker=True)]},
            {"accounts": [account("a", "가", mode="bad-input")]},
            {"accounts": [account("a", "가", amount=False)]},
            {"accounts": [account("a", "가", amount=0.1)]},
            {"accounts": [account("a", "가"), account("b", "가")]},
            {"ratios": []},
        ):
            with self.subTest(fields=list(patch)):
                with self.assertRaises(ValueError) as error:
                    self.store.migrate("demo", dict(self.data, **patch))
                self.assertNotIn("bad-input", str(error.exception))
                self.assertIsNone(self.store.load("demo"))

    def test_rejects_invalid_ratio_layout_sums_and_limits(self):
        for index, row in ((0, [100]), (1, [True, 99]), (4, [0, 12]),
                           (5, [float("nan"), 2, 3]), (8, [10] * 6)):
            with self.subTest(index=index), self.assertRaises(ValueError):
                data = fixture()
                data["ratios"][index] = row
                self.store.migrate("demo", data)
