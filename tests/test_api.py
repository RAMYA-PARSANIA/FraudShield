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
def analyst(client):
    resp = client.post("/api/signup", json={"username": "asha", "password": "correct-horse"})
    assert resp.status_code == 201
    return client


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


def test_recent_and_stats_track_predictions(analyst, gen):
    client = analyst
    before = client.get("/api/stats").json()["total"]
    sent = [payload(gen.generate()) for _ in range(5)]
    for txn in sent:
        client.post("/api/predict", json=txn)

    stats = client.get("/api/stats").json()
    assert stats["total"] == before + 5
    recent = client.get("/api/recent", params={"limit": 5}).json()
    assert [r["txn_id"] for r in recent] == [t["txn_id"] for t in reversed(sent)]


def test_console_needs_sign_in(client):
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"
    assert "FraudShield" in client.get("/login").text
    for path in ("/api/recent", "/api/stats", "/api/cases", "/api/blocked", "/api/model", "/api/reviews.csv"):
        assert client.get(path).status_code == 401, path


def test_console_is_served_after_sign_in(analyst):
    resp = analyst.get("/")
    assert resp.status_code == 200
    assert "Review queue" in resp.text


def test_tiny_amount_with_zero_spend_ratio_is_accepted(client, gen):
    # a 1 rupee card-testing charge on a big spender rounds to a ratio of 0.0
    txn = {**payload(gen.generate()), "amount": 1.0, "amount_to_avg_ratio": 0.0}
    assert client.post("/api/predict", json=txn).status_code == 200


def test_predict_returns_decision(client, gen):
    body = client.post("/api/predict", json=payload(gen.generate(fraud=False))).json()
    assert body["decision"] in ("approve", "review")
    assert body["decision"] == ("review" if body["is_fraud"] else "approve")


def test_signup_login_logout(client):
    creds = {"username": "Ravi", "password": "s3cure-pass"}
    assert client.post("/api/signup", json=creds).status_code == 201
    assert client.get("/api/me").json()["username"] == "ravi"
    assert client.post("/api/signup", json=creds).status_code == 409

    assert client.post("/api/logout").status_code == 204
    assert client.get("/api/me").status_code == 401

    assert client.post("/api/login", json={**creds, "password": "wrong-pass"}).status_code == 401
    assert client.post("/api/login", json=creds).status_code == 200
    assert client.get("/api/me").status_code == 200


def test_signup_rejects_weak_input(client):
    assert client.post("/api/signup", json={"username": "ok_name", "password": "short"}).status_code == 422
    assert client.post("/api/signup", json={"username": "a b", "password": "long-enough"}).status_code == 422


def test_repeated_failed_logins_lock_the_account(client):
    client.post("/api/signup", json={"username": "meera", "password": "right-password"})
    client.post("/api/logout")
    for _ in range(5):
        assert client.post("/api/login", json={"username": "meera", "password": "nope-nope"}).status_code == 401
    locked = client.post("/api/login", json={"username": "meera", "password": "right-password"})
    assert locked.status_code == 429


def test_change_password(analyst):
    change = {"current_password": "wrong-one", "new_password": "brand-new-pass"}
    assert analyst.post("/api/account/password", json=change).status_code == 403
    change["current_password"] = "correct-horse"
    assert analyst.post("/api/account/password", json=change).status_code == 204
    analyst.post("/api/logout")
    assert analyst.post("/api/login", json={"username": "asha", "password": "brand-new-pass"}).status_code == 200


def flagged_case(client):
    gen = TransactionGenerator(customers=50, seed=3, scenario_weights={"card_testing": 1})
    txn = payload(gen.generate(fraud=True))
    assert client.post("/api/predict", json=txn).json()["decision"] == "review"
    return txn


def test_flagged_transaction_opens_a_case(analyst):
    txn = flagged_case(analyst)
    cases = analyst.get("/api/cases").json()
    assert cases["counts"]["open"] == 1
    assert cases["items"][0]["txn_id"] == txn["txn_id"]

    case = analyst.get(f"/api/cases/{txn['txn_id']}").json()
    assert case["status"] == "open"
    assert case["card_history"][0]["txn_id"] == txn["txn_id"]
    assert analyst.get("/api/cases", params={"q": txn["card_id"].lower()}).json()["items"]


def test_confirming_fraud_blocks_the_card(analyst, gen):
    txn = flagged_case(analyst)
    review = {"decision": "confirmed", "note": "customer did not recognise it", "block_card": True}
    case = analyst.post(f"/api/cases/{txn['txn_id']}/review", json=review).json()
    assert case["status"] == "confirmed"
    assert case["reviewed_by"] == "asha"
    assert analyst.post(f"/api/cases/{txn['txn_id']}/review", json=review).status_code == 409

    card = txn["card_id"]
    assert analyst.get(f"/api/cards/{card}").json()["blocked"]["by"] == "asha"
    next_txn = {**payload(gen.generate(fraud=False)), "card_id": card}
    declined = analyst.post("/api/predict", json=next_txn).json()
    assert declined["decision"] == "decline"
    assert declined["is_fraud"]

    stats = analyst.get("/api/stats").json()
    assert stats["declined"] == 1
    assert stats["blocked_cards"] == 1
    assert stats["confirmed"] == 1

    assert analyst.post(f"/api/cards/{card}/unblock").status_code == 200
    assert analyst.post(f"/api/cards/{card}/unblock").status_code == 404
    assert analyst.post("/api/predict", json={**next_txn, "txn_id": "t2"}).json()["decision"] != "decline"


def test_manual_block_and_blocked_list(analyst):
    assert analyst.post("/api/cards/C01234/block", json={"reason": "lost card"}).status_code == 200
    blocked = analyst.get("/api/blocked").json()
    assert blocked[0]["card_id"] == "C01234"
    assert blocked[0]["reason"] == "lost card"
    assert analyst.post("/api/cards/bad%20id/block", json={}).status_code == 422


def test_reviews_export_as_labelled_csv(analyst):
    txn = flagged_case(analyst)
    analyst.post(f"/api/cases/{txn['txn_id']}/review", json={"decision": "legitimate", "note": "=SUM(A1)"})
    resp = analyst.get("/api/reviews.csv")
    assert resp.headers["content-type"].startswith("text/csv")
    header, row = resp.text.strip().splitlines()
    assert "is_fraud" in header.split(",")
    assert txn["txn_id"] in row
    assert "'=SUM(A1)" in row


def test_manual_check_is_not_recorded(analyst, gen):
    resp = analyst.post("/api/check", json=payload(gen.generate()))
    assert resp.status_code == 200
    assert analyst.get("/api/stats").json()["total"] == 0


def test_model_page_shows_candidates_and_feedback(analyst, trained):
    _, info, candidates = trained
    body = analyst.get("/api/model").json()
    assert body["version"] == info["version"]
    assert {c["name"] for c in body["candidates"]} == {c["name"] for c in candidates}
    assert body["feedback"] == {"reviewed": 0, "confirmed": 0, "legitimate": 0, "precision": None}
