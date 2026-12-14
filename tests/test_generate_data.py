from datetime import datetime

from ml.features import FEATURES, MERCHANT_CATEGORIES
from ml.generate_data import IST, TransactionGenerator


def test_same_seed_gives_same_data():
    a = TransactionGenerator(customers=50, seed=7).dataset(500)
    b = TransactionGenerator(customers=50, seed=7).dataset(500)
    assert a == b


def test_transactions_have_model_features():
    txn = TransactionGenerator(customers=10, seed=1).generate()
    assert set(FEATURES) <= set(txn)
    assert txn["merchant_category"] in MERCHANT_CATEGORIES
    assert 0 <= txn["hour"] <= 23
    assert txn["amount"] >= 1


def test_fraud_rate_is_close_to_configured():
    rows = TransactionGenerator(customers=200, fraud_rate=0.05, seed=3).dataset(20000)
    rate = sum(r["is_fraud"] for r in rows) / len(rows)
    assert 0.04 < rate < 0.06


def test_live_transaction_uses_given_time():
    at = datetime(2026, 12, 1, 3, 15, tzinfo=IST)
    txn = TransactionGenerator(customers=10, seed=1).generate(at=at)
    assert txn["hour"] == 3
    assert txn["timestamp"].startswith("2026-12-01T03:15")


def test_card_testing_pattern():
    gen = TransactionGenerator(customers=20, seed=5, scenario_weights={"card_testing": 1})
    for _ in range(200):
        txn = gen.generate(fraud=True)
        assert txn["fraud_type"] == "card_testing"
        assert not txn["card_present"]
        assert txn["amount"] <= 150
        assert txn["minutes_since_last_txn"] <= 4
