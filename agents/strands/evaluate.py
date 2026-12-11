"""Evaluate one admitted Strands attempt with the stock simulator and judge."""

from datetime import datetime
from hashlib import sha256
from importlib import metadata
import json
import os
from pathlib import Path

from harness import engine_registration
from harness.run import EVAL_LLM_CAP, SETUPS, SIM_LLM_CAP, stage

from .reference_inputs import REFERENCE_HEAD, frozen_scenario

PROFILE = "strands"
SCORER_ADAPTER_COMMIT = "e7772dc54fce272cfb13128fd6ef50967960a8fb"
SCORER_ADAPTER_SHA256 = "a0fcd88149de8a43424a1532be2dac6e126861a2feee6885570ea854a47a5b01"


async def evaluate_attempt(scenario, attempt, output, *, admit):
    """Require the controller's exact release and shared atomic admission.

    The asynchronous admission context starts and owns the native worker,
    returning its loopback port and a wrapper for the stock evaluator clients.
    Run one original per evaluator process. The controller owns fan-out.
    """
    reference = frozen_scenario(scenario)
    if type(attempt) is not int or attempt not in (1, 2, 3):
        raise ValueError("Expected an attempt ordinal from 1 through 3")
    if not output.is_absolute() or output.resolve() != output or output.exists():
        raise ValueError("Expected a fresh, unredirected absolute output directory")
    if sha256(Path(engine_registration.__file__).read_bytes()).hexdigest() != SCORER_ADAPTER_SHA256:
        raise ValueError("The scorer registration differs from the pinned adapter")
    if metadata.version("litellm") != "1.105.3":
        raise ValueError("Expected the comparison's pinned LiteLLM evaluator version")

    with engine_registration.native_engine_registration(PROFILE):
        async with admit(scenario, attempt, reference.digest) as (port, client_route):
            if type(port) is not int or not 0 < port < 65536 or not callable(client_route):
                raise ValueError("Admission must supply the owned worker and evaluator routes")
            output.mkdir(mode=0o700)
            stage(output, [scenario])
            timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            await _evaluate(output, timestamp, port, client_route)

        artifact = output / "eval" / "results" / timestamp / scenario / "run_1.json"
        if artifact.resolve() != artifact or not artifact.is_file():
            raise ValueError("Missing or redirected scorer artifact")
        raw = artifact.read_bytes()
        score = json.loads(raw)
        if (score.get("scenario_slug"), score.get("run_index")) != (scenario, 1):
            raise ValueError("The evaluator returned a different scenario or index")
        result = {
            "engine": PROFILE,
            "reference_head": REFERENCE_HEAD,
            "scenario": scenario,
            "scenario_sha256": reference.digest,
            "attempt": attempt,
            "scorer_adapter_commit": SCORER_ADAPTER_COMMIT,
            "scorer_adapter_sha256": SCORER_ADAPTER_SHA256,
            "scorer_adapter": "Native engine registration for tracker vocabulary and judge discovery.",
            "artifact": artifact.relative_to(output).as_posix(),
            "artifact_sha256": sha256(raw).hexdigest(),
        }
        with (output / "attempt.json").open("x", encoding="utf-8") as receipt:
            json.dump(result, receipt, indent=2)
            receipt.write("\n")
        return result


async def _evaluate(output, timestamp, port, client_route):
    from rasa.builder.copilot.mcp_server.tools.artifact_writer import write_experiment_summary
    from rasa.builder.copilot.mcp_server.tools.eval_config import build_llm_client, load_conftest
    from rasa.builder.copilot.mcp_server.tools.evaluate_agent import run_scenarios
    from rasa.builder.copilot.mcp_server.tools.scenario import load_scenario
    from rasa.builder.runtime import client as runtime_client

    setup = SETUPS["lg"]
    runtime_client._MESSAGE_TIMEOUT_S = setup.turn_timeout_s
    os.environ["EVAL_AGENT"] = PROFILE
    conftest = load_conftest(output)
    scenario, = sorted((output / "eval" / "scenarios").glob("*.yml"))
    simulator = build_llm_client(conftest.simulation.llm)
    judge = build_llm_client(conftest.evaluation.llm)
    with client_route(simulator, judge) as (simulator, judge):
        entries, elapsed = await run_scenarios(
            scenarios=[load_scenario(scenario)],
            project_path=output,
            experiment_timestamp=timestamp,
            run_count=1,
            parallelism=1,
            rasa_server_url=f"http://127.0.0.1:{port}",
            simulation_llm_client=simulator,
            eval_llm_client=judge,
            eval_llm_config=conftest.evaluation.llm,
            show_tracker_events=True,
            evaluate_tool_calls=True,
            simulation_max_concurrent_llm_calls=SIM_LLM_CAP,
            eval_max_concurrent_llm_calls=EVAL_LLM_CAP,
            per_run_timeout_s=setup.run_timeout_s,
        )
    if entries:
        write_experiment_summary(output, timestamp, entries, wall_clock_s=elapsed)
