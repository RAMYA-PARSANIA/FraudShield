import pytest

from simulator.simulator import Simulator, outcome


@pytest.mark.parametrize("actual,predicted,expected", [
    (True, True, "caught"),
    (True, False, "missed"),
    (False, True, "false_alarm"),
    (False, False, "clear"),
])
def test_outcome(actual, predicted, expected):
    assert outcome(actual, predicted) == expected


def test_surge_raises_rate_and_fraud():
    normal = Simulator("http://api", 5, "normal", 10, 0.02, 100, 10, seed=1)
    surge = Simulator("http://api", 5, "surge", 10, 0.02, 100, 10, seed=1)
    assert surge.rate == normal.rate * 10
    assert surge.generator.fraud_rate > normal.generator.fraud_rate
    assert surge.generator.scenario_weights["card_testing"] > normal.generator.scenario_weights["card_testing"]
