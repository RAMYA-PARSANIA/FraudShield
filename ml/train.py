"""Train the candidate models, pick the best one and save it with its metrics."""

import argparse
import hashlib
import json
import os
import subprocess
import time
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler

from ml.config import ROOT, load_config, resolve
from ml.features import CATEGORICAL_FEATURES, MERCHANT_CATEGORIES, NUMERIC_FEATURES, BOOLEAN_FEATURES, TARGET
from ml.model import to_frame

SKEWED = ["amount", "distance_from_home_km", "minutes_since_last_txn", "txn_count_24h", "amount_to_avg_ratio"]

MODELS = {
    "logistic_regression": lambda seed, p: LogisticRegression(
        class_weight="balanced", max_iter=2000, random_state=seed, **p
    ),
    "random_forest": lambda seed, p: RandomForestClassifier(
        class_weight="balanced_subsample", n_jobs=-1, random_state=seed, **p
    ),
    "hist_gradient_boosting": lambda seed, p: HistGradientBoostingClassifier(
        class_weight="balanced", random_state=seed, **p
    ),
}


def preprocessor():
    skewed = Pipeline([("log", FunctionTransformer(np.log1p)), ("scale", StandardScaler())])
    other = [c for c in NUMERIC_FEATURES if c not in SKEWED] + BOOLEAN_FEATURES
    return ColumnTransformer([
        ("skewed", skewed, SKEWED),
        ("other", StandardScaler(), other),
        ("cat", OneHotEncoder(categories=[MERCHANT_CATEGORIES], handle_unknown="ignore", sparse_output=False),
         CATEGORICAL_FEATURES),
    ])


def build_candidates(candidates, seed):
    return {
        name: Pipeline([("prep", preprocessor()), ("clf", MODELS[name](seed, params or {}))])
        for name, params in candidates.items()
    }


def best_threshold(y, scores):
    """Decision threshold with the best F1 score."""
    precision, recall, thresholds = precision_recall_curve(y, scores)
    f1 = 2 * precision * recall / np.maximum(precision + recall, 1e-12)
    return float(thresholds[np.argmax(f1[:-1])])


def evaluate(y, scores, threshold):
    pred = scores >= threshold
    return {
        "precision": round(precision_score(y, pred, zero_division=0), 4),
        "recall": round(recall_score(y, pred), 4),
        "f1": round(f1_score(y, pred), 4),
        "average_precision": round(average_precision_score(y, scores), 4),
        "roc_auc": round(roc_auc_score(y, scores), 4),
    }


def model_version(base):
    sha = os.environ.get("GIT_COMMIT", "")[:7]
    if not sha:
        try:
            sha = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            sha = "local"
    return f"{base}-{sha}"


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def train(cfg, data_path, out_dir):
    tcfg = cfg["training"]
    seed = tcfg["seed"]

    df = pd.read_csv(data_path)
    X, y = to_frame(df), df[TARGET].astype(int)

    X_rest, X_test, y_rest, y_test = train_test_split(
        X, y, test_size=tcfg["test_size"], stratify=y, random_state=seed
    )
    val_share = tcfg["val_size"] / (1 - tcfg["test_size"])
    X_train, X_val, y_train, y_val = train_test_split(
        X_rest, y_rest, test_size=val_share, stratify=y_rest, random_state=seed
    )

    metric = tcfg["selection_metric"]
    results = []
    for name, pipeline in build_candidates(tcfg["candidates"], seed).items():
        start = time.perf_counter()
        pipeline.fit(X_train, y_train)
        seconds = time.perf_counter() - start
        scores = pipeline.predict_proba(X_val)[:, 1]
        threshold = best_threshold(y_val, scores)
        results.append({
            "name": name,
            "pipeline": pipeline,
            "threshold": threshold,
            "val_metrics": evaluate(y_val, scores, threshold),
            "train_seconds": round(seconds, 2),
        })

    winner = max(results, key=lambda r: r["val_metrics"][metric])
    test_scores = winner["pipeline"].predict_proba(X_test)[:, 1]

    info = {
        "name": cfg["model"]["name"],
        "version": model_version(cfg["model"]["version"]),
        "model_type": winner["name"],
        "threshold": round(winner["threshold"], 4),
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data": {
            "rows": len(df),
            "fraud_rate": round(float(y.mean()), 4),
            "sha256": file_sha256(data_path)[:16],
        },
        "test_metrics": evaluate(y_test, test_scores, winner["threshold"]),
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"pipeline": winner["pipeline"], "threshold": winner["threshold"], "info": info},
                out_dir / "model.joblib")
    candidates = [{k: v for k, v in r.items() if k != "pipeline"} for r in results]
    with open(out_dir / "metrics.json", "w") as f:
        json.dump({**info, "selection_metric": metric, "candidates": candidates}, f, indent=2)

    return info, candidates


def print_report(info, candidates, metric):
    print(f"{'candidate':<24}{'val ' + metric:>22}{'precision':>11}{'recall':>9}{'f1':>8}{'secs':>8}")
    for c in sorted(candidates, key=lambda c: -c["val_metrics"][metric]):
        m = c["val_metrics"]
        mark = " *" if c["name"] == info["model_type"] else ""
        print(f"{c['name']:<24}{m[metric]:>22.4f}{m['precision']:>11.4f}{m['recall']:>9.4f}"
              f"{m['f1']:>8.4f}{c['train_seconds']:>8.2f}{mark}")
    t = info["test_metrics"]
    print(f"\nselected {info['model_type']} as {info['version']} (threshold {info['threshold']})")
    print(f"test: precision {t['precision']}  recall {t['recall']}  f1 {t['f1']}  "
          f"average_precision {t['average_precision']}  roc_auc {t['roc_auc']}")


def main():
    parser = argparse.ArgumentParser(description="Train and select the fraud model")
    parser.add_argument("--config")
    parser.add_argument("--data")
    parser.add_argument("--out")
    args = parser.parse_args()

    cfg = load_config(args.config)
    data_path = resolve(args.data or cfg["data"]["path"])
    out_dir = resolve(args.out or cfg["artifacts_dir"])

    info, candidates = train(cfg, data_path, out_dir)
    print_report(info, candidates, cfg["training"]["selection_metric"])


if __name__ == "__main__":
    main()
