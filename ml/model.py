import joblib
import pandas as pd

from ml.features import BOOLEAN_FEATURES, FEATURES


def to_frame(records):
    """Turn transaction dicts (or a DataFrame) into the model's input frame."""
    df = records if isinstance(records, pd.DataFrame) else pd.DataFrame.from_records(records)
    X = df[FEATURES].copy()
    X[BOOLEAN_FEATURES] = X[BOOLEAN_FEATURES].astype(int)
    return X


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
        probs = self.pipeline.predict_proba(to_frame(records))[:, 1]
        return [(float(p), bool(p >= self.threshold)) for p in probs]
