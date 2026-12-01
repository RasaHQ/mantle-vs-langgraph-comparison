"""Run the stock evaluator against the offline order-status fixture."""

import asyncio
from functools import partial
from importlib.metadata import version
import json
import os
from pathlib import Path
import sys

from .evaluate import evaluate_pipecat_attempt
from .fixture_evaluator import metered_evaluator
from .fixture_network import deny_other_sockets

SCENARIO = "order_status_happy_path"
CONSTRUCTION_KEY = "synthetic-unused-construction-key"


async def run(binding):
    worker, gateway = binding["worker_port"], binding["gateway_port"]
    deny_other_sockets({("127.0.0.1", worker), ("127.0.0.1", gateway)})
    if version("litellm") != "1.105.3":
        raise ValueError("Expected the evaluator's pinned LiteLLM package")
    os.environ.update(OPENAI_API_KEY=CONSTRUCTION_KEY, RASA_FEATURE_FLAG_SIM_EVAL_EXTENDED="true",
                      RASA_COLLECT_ENGINE_TOKEN_USAGE="1", LITELLM_LOCAL_MODEL_COST_MAP="True")
    origin = f"http://127.0.0.1:{gateway}/v1"
    roles = {role: (origin, binding[role], CONSTRUCTION_KEY) for role in ("judge", "simulator")}

    def admit(scenario, attempt, _):
        if (scenario, attempt) != (SCENARIO, 1):
            raise ValueError("Unexpected offline sample selection")
        return worker, partial(metered_evaluator, binding=roles)

    await evaluate_pipecat_attempt(SCENARIO, 1, Path(binding["results"]), admit=admit)


if __name__ == "__main__":
    asyncio.run(run(json.load(sys.stdin)))
