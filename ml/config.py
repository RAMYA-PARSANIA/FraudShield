from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = Path(__file__).resolve().parent / "config.yaml"


def load_config(path=None):
    with open(path or DEFAULT_CONFIG) as f:
        return yaml.safe_load(f)


def resolve(path):
    """Paths in the config are relative to the repo root."""
    path = Path(path)
    return path if path.is_absolute() else ROOT / path
