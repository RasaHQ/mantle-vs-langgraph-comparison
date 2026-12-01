"""Verify the pinned scenario and evaluator inputs before selecting an attempt."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REFERENCE_HEAD = "60a2eac4df5e9e45014c1de317ed68750790c906"
REFERENCE_INPUTS_SHA256 = "221e9a78890e4ce1bdd83b88d815e535a7549e3be290bec96802858940c5bba1"


@dataclass(frozen=True)
class Scenario:
    path: str
    digest: str


def reference_scenarios():
    paths = sorted((ROOT / "scenarios").glob("*/*.yml"))
    scenarios = {
        path.stem: Scenario(path.relative_to(ROOT).as_posix(), sha256(path.read_bytes()).hexdigest())
        for path in paths
    }
    inputs = {
        "harness_config_sha256": sha256((ROOT / "harness/conftest.yml").read_bytes()).hexdigest(),
        "scenarios": {item.path: item.digest for item in scenarios.values()},
    }
    digest = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode())
    if len(paths) != 31 or len(scenarios) != 31 or digest.hexdigest() != REFERENCE_INPUTS_SHA256:
        raise ValueError("The scenario or evaluator inputs differ from the reference")
    return scenarios


def frozen_scenario(slug):
    try:
        return reference_scenarios()[slug]
    except KeyError as error:
        raise ValueError("Unknown reference scenario") from error
