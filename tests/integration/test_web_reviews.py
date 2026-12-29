"""WEB-001 화면에 포함할 가상 시나리오를 INT-001 결과와 대조한다."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.api import review_balances
from backend.brokers import VirtualReply
from backend.database import SettingsStore
from backend.security import CredentialRef
from tests.integration.test_account_scopes import sample_settings


FIXTURE = Path(__file__).resolve().parents[2] / "web" / "reviews.json"


def demo_reviews():
    at = datetime(2026, 12, 28, 10, 30, tzinfo=timezone(timedelta(hours=9)))
    with SettingsStore() as store:
        settings = store.migrate("demo", sample_settings())
        plans = [p for p in settings.accounts if p.scope.environment == "paper"]
        kis, nh = (p.scope for p in plans)
        refs = [CredentialRef(p.scope, at + timedelta(minutes=1), "active", True) for p in plans]
        zero = VirtualReply(kis, at, "ok", {"output2": [{"tot_evlu_amt": "0"}]})
        ok = VirtualReply(nh, at, "ok", {"Output_0": {"tot_aet_amt": "300"}})
        cases = []
        for permissions, replies in (
            (refs, [zero, VirtualReply(nh, at, "timeout")]),
            (refs, [zero, ok]),
            ([], []),
        ):
            review = review_balances(
                store, "demo", "paper", permissions, replies, started_at=at, now=at
            )
            amounts = {s.scope: s.balance_krw for s in review.summary.snapshots}
            reasons = dict(review.reasons)
            cases.append({
                "status": review.status,
                "total": review.summary.total_krw,
                "orderAllowed": review.order_allowed,
                "riskIncreaseAllowed": review.risk_increase_allowed,
                "accounts": [
                    {
                        "broker": p.scope.broker_id,
                        "id": p.scope.account_id,
                        "planned": p.amount,
                        "balance": amounts.get(p.scope),
                        "reason": reasons.get(p.scope),
                    }
                    for p in plans
                ],
            })
        return {"environment": "paper", "asOf": at.isoformat(), "cases": cases}


class WebReviewTests(unittest.TestCase):
    def test_bundled_examples_match_offline_reviews(self):
        self.assertEqual(json.loads(FIXTURE.read_text(encoding="utf-8")), demo_reviews())
