"""Quality gate: exits non-zero when a newly trained model should not be deployed.

The model must meet the minimum precision and recall from config.yaml and must
not be worse than the model currently in production (if one is reachable).
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

from ml.config import load_config, resolve

GATED_METRICS = ["precision", "recall"]
COMPARED_METRICS = ["precision", "recall", "average_precision"]


def check(metrics, gate, baseline=None):
    results = []
    for name in GATED_METRICS:
        value, floor = metrics[name], gate[f"min_{name}"]
        results.append((value >= floor, f"{name} {value:.4f}, minimum {floor:.2f}"))

    if baseline:
        for name in COMPARED_METRICS:
            value, prod = metrics[name], baseline[name]
            allowed = prod - gate["max_drop"]
            results.append((value >= allowed, f"{name} {value:.4f}, production {prod:.4f} (lowest allowed {allowed:.4f})"))
    return results


def load_baseline(source):
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=5) as resp:
            data = json.load(resp)
    else:
        with open(source) as f:
            data = json.load(f)
    return data["version"], data["test_metrics"]


def main():
    parser = argparse.ArgumentParser(description="Model quality gate")
    parser.add_argument("--config")
    parser.add_argument("--metrics", help="metrics.json written by ml.train")
    parser.add_argument("--baseline", help="production model info: URL of /model-info or a metrics.json file")
    args = parser.parse_args()

    cfg = load_config(args.config)
    metrics_path = resolve(args.metrics or resolve(cfg["artifacts_dir"]) / "metrics.json")
    with open(metrics_path) as f:
        new = json.load(f)

    baseline = None
    if args.baseline:
        try:
            prod_version, baseline = load_baseline(args.baseline)
            print(f"production model: {prod_version}")
        except (OSError, urllib.error.URLError, KeyError, ValueError) as e:
            print(f"no production model at {args.baseline} ({e}); skipping comparison")

    print(f"quality gate for {new['version']} ({new['model_type']})")
    results = check(new["test_metrics"], cfg["quality_gate"], baseline)
    for passed, message in results:
        print(f"  {'PASS' if passed else 'FAIL'}  {message}")

    if all(passed for passed, _ in results):
        print("gate passed")
        return 0
    print("gate failed: model will not be deployed")
    return 1


if __name__ == "__main__":
    sys.exit(main())
