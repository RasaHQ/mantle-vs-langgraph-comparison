"""Verify the original scenario cohort and evaluator configuration."""

from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REFERENCE_HEAD = "60a2eac4df5e9e45014c1de317ed68750790c906"
REFERENCE_INPUTS_SHA256 = "221e9a78890e4ce1bdd83b88d815e535a7549e3be290bec96802858940c5bba1"


def reference_scenarios():
    paths = sorted((ROOT / "scenarios").glob("*/*.yml"))
    scenarios = {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest() for path in paths}
    inputs = {
        "harness_config_sha256": sha256((ROOT / "harness/conftest.yml").read_bytes()).hexdigest(),
        "scenarios": scenarios,
    }
    digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    by_slug = {path.stem: (path, scenarios[path.relative_to(ROOT).as_posix()]) for path in paths}
    if len(paths) != 31 or len(by_slug) != 31 or digest != REFERENCE_INPUTS_SHA256:
        raise ValueError("The stock scenario or evaluator configuration differs")
    return by_slug
