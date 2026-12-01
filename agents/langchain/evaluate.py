"""Evaluate one admitted LangChain conversation with the shared simulator and judge."""

from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path

from harness.run import EVAL_LLM_CAP, SETUPS, SIM_LLM_CAP, log, stage

from .reference_inputs import REFERENCE_HEAD, frozen_scenario

SCORER_ADAPTER_COMMIT = "e7772dc54fce272cfb13128fd6ef50967960a8fb"
SCORER_MODULE_SHA256 = "a0fcd88149de8a43424a1532be2dac6e126861a2feee6885570ea854a47a5b01"


def _registered_scorer():
    from harness import engine_registration

    if sha256(Path(engine_registration.__file__).read_bytes()).hexdigest() != SCORER_MODULE_SHA256:
        raise ValueError("Unexpected native engine registration source")
    return engine_registration.native_engine_registration("langchain")


async def evaluate_langchain_attempt(scenario, attempt, output: Path, *, admit):
    """Stage a stock attempt and return its original evaluator result directory.

    The admission callback validates the release and atomically reserves the
    attempt. It returns the owned agent port and a context manager factory
    that binds the stock simulator and judge clients to the admitted route.
    The isolated evaluator process supplies the pinned registration module.
    """
    reference = frozen_scenario(scenario)
    if type(attempt) is not int or attempt not in (1, 2, 3):
        raise ValueError("Expected an attempt ordinal from 1 through 3")
    if not output.is_absolute() or output.resolve() != output or output.exists():
        raise ValueError("Expected a fresh, unredirected absolute output directory")

    with _registered_scorer():
        port, client_route = admit(scenario, attempt, reference.digest)
        if type(port) is not int or not 1024 <= port <= 65535 or not callable(client_route):
            raise ValueError("Admission must provide the agent and evaluator routes")
        output.mkdir(mode=0o700)
        stage(output, [scenario])
        setup = replace(SETUPS["lg"], name="langchain", engine="langchain", parallelism=1)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        await _evaluate(setup, output, f"http://127.0.0.1:{port}", timestamp, 1,
                       client_route=client_route)

    result = output / "eval" / "results" / timestamp
    artifact = result / scenario / "run_1.json"
    if artifact.resolve() != artifact or not artifact.is_file():
        raise ValueError("Missing or redirected evaluator artifact")
    raw = artifact.read_bytes()
    score = json.loads(raw)
    if (score.get("scenario_slug"), score.get("run_index")) != (scenario, 1):
        raise ValueError("The evaluator returned a different scenario or index")
    (output / "attempt.json").write_text(json.dumps({
        "reference_head": REFERENCE_HEAD,
        "assertion_adapter_commit": SCORER_ADAPTER_COMMIT,
        "assertion_adapter_disclosure": "Native langchain engine registered for the reference tracker vocabulary.",
        "scenario": scenario,
        "scenario_sha256": reference.digest,
        "attempt": attempt,
        "artifact": artifact.relative_to(output).as_posix(),
        "artifact_sha256": sha256(raw).hexdigest(),
    }, indent=2) + "\n")
    return result


async def _evaluate(
    setup, project: Path, server_url: str, timestamp: str, runs: int, *, client_route,
) -> None:
    from rasa.builder.copilot.mcp_server.tools.artifact_writer import write_experiment_summary
    from rasa.builder.copilot.mcp_server.tools.eval_config import build_llm_client, load_conftest
    from rasa.builder.copilot.mcp_server.tools.evaluate_agent import run_scenarios
    from rasa.builder.copilot.mcp_server.tools.scenario import load_scenario

    from rasa.builder.runtime import client as runtime_client

    # The harness waits 30s for a reply to one user turn. Set it per setup.
    runtime_client._MESSAGE_TIMEOUT_S = setup.turn_timeout_s
    os.environ["EVAL_AGENT"] = setup.engine

    conftest = load_conftest(project)
    scenarios = [load_scenario(p) for p in sorted((project / "eval" / "scenarios").glob("*.yml"))]
    total = len(scenarios) * runs
    done = 0

    def on_run_finished() -> None:
        nonlocal done
        done += 1
        if done % 5 == 0 or done == total:
            log(f"{setup.name}: {done}/{total} conversations")

    simulator = build_llm_client(conftest.simulation.llm)
    judge = build_llm_client(conftest.evaluation.llm)
    with client_route(simulator, judge) as (simulator, judge):
        entries, wall_clock_s = await run_scenarios(
            scenarios=scenarios,
            project_path=project,
            experiment_timestamp=timestamp,
            run_count=runs,
            parallelism=setup.parallelism,
            rasa_server_url=server_url,
            simulation_llm_client=simulator,
            eval_llm_client=judge,
            eval_llm_config=conftest.evaluation.llm,
            show_tracker_events=True,
            evaluate_tool_calls=True,
            simulation_max_concurrent_llm_calls=SIM_LLM_CAP,
            eval_max_concurrent_llm_calls=EVAL_LLM_CAP,
            per_run_timeout_s=setup.run_timeout_s,
            on_run_finished=on_run_finished,
        )
    if entries:
        write_experiment_summary(project, timestamp, entries, wall_clock_s=wall_clock_s)
