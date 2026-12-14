import pytest
from fastapi.testclient import TestClient

from ml.generate_data import TransactionGenerator

LABELS = ("is_fraud", "fraud_type")


def payload(txn):
    return {k: v for k, v in txn.items() if k not in LABELS}


@pytest.fixture()
def client(trained, monkeypatch):
    artifacts, _, _ = trained
    monkeypatch.setenv("MODEL_PATH", str(artifacts / "model.joblib"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def gen():
    return TransactionGenerator(customers=50, seed=21)


def test_health(client, trained):
    _, info, _ = trained
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["model_version"] == info["version"]


def test_model_info_has_metrics(client):
    info = client.get("/model-info").json()
    assert {"precision", "recall", "roc_auc"} <= set(info["test_metrics"])
    assert "served_by" in info


def test_predict_returns_score(client, gen):
    resp = client.post("/api/predict", json=payload(gen.generate(fraud=False)))
    assert resp.status_code == 200
    body = resp.json()
    assert 0 <= body["fraud_probability"] <= 1
    assert body["model_version"]
    assert resp.headers["X-Served-By"] == body["served_by"]


def test_card_testing_is_flagged_with_signals(client):
    gen = TransactionGenerator(customers=50, seed=3, scenario_weights={"card_testing": 1})
    body = client.post("/api/predict", json=payload(gen.generate(fraud=True))).json()
    assert body["is_fraud"]
    assert body["risk_signals"]


def test_rejects_invalid_transaction(client, gen):
    txn = payload(gen.generate())
    assert client.post("/api/predict", json={**txn, "amount": -5}).status_code == 422
    assert client.post("/api/predict", json={**txn, "merchant_category": "casino"}).status_code == 422
    assert client.post("/api/predict", json={"amount": 100}).status_code == 422


def test_recent_and_stats_track_predictions(client, gen):
    before = client.get("/api/stats").json()["total"]
    sent = [payload(gen.generate()) for _ in range(5)]
    for txn in sent:
        client.post("/api/predict", json=txn)

    stats = client.get("/api/stats").json()
    assert stats["total"] == before + 5
    recent = client.get("/api/recent", params={"limit": 5}).json()
    assert [r["txn_id"] for r in recent] == [t["txn_id"] for t in reversed(sent)]


def test_dashboard_is_served(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "FraudShield" in resp.text


def test_tiny_amount_with_zero_spend_ratio_is_accepted(client, gen):
    # a 1 rupee card-testing charge on a big spender rounds to a ratio of 0.0
    txn = {**payload(gen.generate()), "amount": 1.0, "amount_to_avg_ratio": 0.0}
    assert client.post("/api/predict", json=txn).status_code == 200
