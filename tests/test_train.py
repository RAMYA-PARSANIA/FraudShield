import json

import numpy as np

from ml.generate_data import TransactionGenerator
from ml.model import FraudModel
from ml.train import best_threshold


def test_writes_model_and_metrics(trained):
    out, info, candidates = trained
    assert (out / "model.joblib").exists()
    metrics = json.loads((out / "metrics.json").read_text())
    assert metrics["version"] == info["version"]
    assert {c["name"] for c in metrics["candidates"]} == {"logistic_regression", "random_forest"}


def test_selects_candidate_with_best_validation_score(trained):
    _, info, candidates = trained
    best = max(candidates, key=lambda c: c["val_metrics"]["average_precision"])
    assert info["model_type"] == best["name"]


def test_saved_model_scores_transactions(trained):
    out, info, _ = trained
    model = FraudModel.load(out / "model.joblib")
    gen = TransactionGenerator(customers=20, seed=2)
    results = model.score([gen.generate(fraud=False), gen.generate(fraud=True)])
    assert len(results) == 2
    assert all(0 <= p <= 1 for p, _ in results)
    assert model.version == info["version"]


def test_model_catches_obvious_fraud(trained):
    out, _, _ = trained
    model = FraudModel.load(out / "model.joblib")
    gen = TransactionGenerator(customers=20, seed=4, scenario_weights={"card_testing": 1})
    flagged = [f for _, f in model.score([gen.generate(fraud=True) for _ in range(50)])]
    assert sum(flagged) >= 45


def test_best_threshold_separates_clean_scores():
    y = np.array([0, 0, 0, 1, 1])
    scores = np.array([0.1, 0.2, 0.3, 0.8, 0.9])
    assert 0.3 < best_threshold(y, scores) <= 0.8
