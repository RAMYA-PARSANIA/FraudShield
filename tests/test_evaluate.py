import json

from ml.evaluate import check, load_baseline

GATE = {"min_precision": 0.8, "min_recall": 0.75, "max_drop": 0.02}
GOOD = {"precision": 0.9, "recall": 0.85, "average_precision": 0.9}


def passed(results):
    return all(ok for ok, _ in results)


def test_good_model_passes():
    assert passed(check(GOOD, GATE))


def test_low_recall_fails():
    assert not passed(check({**GOOD, "recall": 0.6}, GATE))


def test_low_precision_fails():
    assert not passed(check({**GOOD, "precision": 0.7}, GATE))


def test_small_drop_against_production_is_allowed():
    baseline = {**GOOD, "recall": 0.86}
    assert passed(check(GOOD, GATE, baseline))


def test_worse_than_production_fails():
    baseline = {**GOOD, "average_precision": 0.95}
    assert not passed(check(GOOD, GATE, baseline))


def test_load_baseline_from_file(tmp_path):
    path = tmp_path / "metrics.json"
    path.write_text(json.dumps({"version": "1.0.0-abc1234", "test_metrics": GOOD}))
    assert load_baseline(str(path)) == ("1.0.0-abc1234", GOOD)
