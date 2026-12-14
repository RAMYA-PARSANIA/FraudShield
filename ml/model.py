import joblib
import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, TransformerMixin

from ml.features import BOOLEAN_FEATURES, CATEGORICAL_FEATURES, MERCHANT_CATEGORIES, NUMERIC_FEATURES, SKEWED_FEATURES

NUMBER_COLUMNS = NUMERIC_FEATURES + BOOLEAN_FEATURES


def to_columns(records):
    """Model input from a DataFrame or a list of transaction dicts.

    Lists are turned into plain column lists rather than a DataFrame: the API
    scores one transaction at a time and pandas overhead would dominate.
    """
    if isinstance(records, pd.DataFrame):
        return records
    return {col: [r[col] for r in records] for col in NUMBER_COLUMNS + CATEGORICAL_FEATURES}


class FeatureEncoder(BaseEstimator, TransformerMixin):
    """Log-scales skewed numbers, standardises all numbers and one-hot encodes the category."""

    def fit(self, X, y=None):
        numbers = self._numbers(X)
        self.mean_ = numbers.mean(axis=0)
        self.scale_ = numbers.std(axis=0)
        self.scale_[self.scale_ == 0] = 1.0
        return self

    def transform(self, X):
        numbers = (self._numbers(X) - self.mean_) / self.scale_
        category = np.asarray(X["merchant_category"], dtype=object)
        onehot = (category[:, None] == np.array(MERCHANT_CATEGORIES, dtype=object)).astype(float)
        return np.hstack([numbers, onehot])

    @staticmethod
    def _numbers(X):
        cols = []
        for name in NUMBER_COLUMNS:
            values = np.asarray(X[name], dtype=float)
            cols.append(np.log1p(values) if name in SKEWED_FEATURES else values)
        return np.column_stack(cols)


class FraudModel:
    def __init__(self, bundle):
        self.pipeline = bundle["pipeline"]
        self.threshold = bundle["threshold"]
        self.info = bundle["info"]

    @classmethod
    def load(cls, path):
        return cls(joblib.load(path))

    @property
    def version(self):
        return self.info["version"]

    def score(self, records):
        """Fraud probability and decision for each transaction."""
        probs = self.pipeline.predict_proba(to_columns(records))[:, 1]
        return [(float(p), bool(p >= self.threshold)) for p in probs]
