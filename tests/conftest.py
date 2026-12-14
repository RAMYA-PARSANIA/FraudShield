import pytest

from ml.config import load_config
from ml.generate_data import TransactionGenerator, write_csv
from ml.train import train


@pytest.fixture(scope="session")
def trained(tmp_path_factory):
    """A small model trained once for the whole test run."""
    tmp = tmp_path_factory.mktemp("train")
    data = tmp / "transactions.csv"
    write_csv(TransactionGenerator(customers=300, fraud_rate=0.05, seed=11).dataset(6000), data)

    cfg = load_config()
    cfg["training"]["candidates"] = {
        "logistic_regression": {},
        "random_forest": {"n_estimators": 30, "max_depth": 8},
    }
    info, candidates = train(cfg, data, tmp / "artifacts")
    return tmp / "artifacts", info, candidates
