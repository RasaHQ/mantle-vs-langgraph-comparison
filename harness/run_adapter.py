"""Run one adapter framework: ./run.sh <framework> [--dry-run | --smoke].

--dry-run makes no model call: it checks the binding and exercises that
framework's provider-free fixture. Without --dry-run the run is live
(harness/adapter_live.py) and needs OPENAI_API_KEY and RASA_LICENSE in the
environment or .env; it refuses before any model call when they are missing.
"""
import argparse
import http.client
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from fixture_gateway import fixture_gateway
from adapter_bindings import build_binding
from deepagents_fixture import exercise_deepagents
from livekit_fixture import exercise as exercise_livekit
from run import prepare_environment

ROOT = Path(__file__).resolve().parents[1]

# Adapter owners should replace each pending entry with the module, environment,
# binding builder and fixture identifier that their worker actually accepts.
BINDINGS = {
    "agno": {"module": "agents.agno.worker", "environment": ".venv-agno", "binding": "nested", "fixture": "agents.agno.qualify"},
    "crewai": {"module": "harness.crewai_server", "environment": ".venv-crewai", "binding": "nested", "fixture": None},
    "deepagents": {"module": "agents.deepagents.server", "environment": ".venv-deepagents", "binding": "nested", "fixture": None},
    "langchain": {"module": "agents.langchain.worker", "environment": ".venv-langchain", "binding": "flat", "fixture": None},
    "livekit": {"module": "agents.livekit.server", "environment": ".venv-livekit", "binding": "flat", "fixture": "agents.livekit.qualify"},
    "pipecat": {"module": "agents.pipecat.server", "environment": ".venv-pipecat", "binding": "file", "fixture": None},
    "strands": {"module": "agents.strands.worker", "environment": ".venv-strands", "binding": "flat", "fixture": "harness.strands_fixture"},
}



def exercise_gateway():
    """Check the shared scripted gateway; this does not exercise an adapter."""
    capability = secrets.token_hex(24)
    with fixture_gateway(capability, lambda path, body: {"route": path}) as port:
        for route in ("/v1/responses", "/v1/chat/completions", "/v1/embeddings"):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                connection.request("POST", route, "{}", {"Authorization": "Bearer " + capability})
                response = connection.getresponse()
                data = json.loads(response.read())
                if response.status != 200 or data.get("route") != route:
                    raise RuntimeError("scripted gateway check failed")
            finally:
                connection.close()

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("framework", choices=sorted(BINDINGS))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--results-dir", type=Path, default=Path("results"))
    args = parser.parse_args(argv)
    if not args.dry_run:
        prepare_environment()
        python = ROOT / ".venv-rasa" / "bin" / "python"
        if not python.is_file():
            parser.error("Rasa evaluator environment is missing; run ./setup.sh first")
        command = [str(python), str(ROOT / "harness" / "adapter_live.py"), args.framework]
        if args.smoke:
            command.append("--smoke")
        if args.results_dir != Path("results"):
            command.extend(["--results-dir", str(args.results_dir)])
        return subprocess.call(command, cwd=ROOT)
    if args.framework == 'pipecat':
        python = ROOT / '.venv-pipecat' / 'bin' / 'python'
        if not python.is_file():
            parser.error('Missing Pipecat environment; run ./setup.sh --adapters')
        return subprocess.run([str(python), '-m', 'harness.pipecat_dry_run'], cwd=ROOT).returncode
    exercise_gateway()
    spec = BINDINGS[args.framework]
    binding_checked = args.framework in {"agno", "crewai", "deepagents", "langchain", "livekit", "strands"}
    if binding_checked:
        build_binding(args.framework, agent=(21001, "a" * 32), retrieval=(21002, "b" * 32),
                      mcp=(21003, "c" * 32), scratch=ROOT, tokenizer_cache=ROOT)
    if args.framework == 'crewai':
        with tempfile.TemporaryDirectory(prefix='crewai-dry-run-') as directory:
            return subprocess.call([sys.executable, str(ROOT / 'harness' / 'crewai_fixture.py'),
                                    '--scratch', directory], cwd=ROOT)
    if args.framework == 'strands':
        with tempfile.TemporaryDirectory(prefix='strands-dry-run-') as directory:
            return subprocess.call([sys.executable, str(ROOT / 'harness' / 'strands_fixture.py'),
                                    '--scratch', directory], cwd=ROOT)
    fixture_exercised = False
    fixture_report = {}
    if args.framework == "deepagents":
        exercise_deepagents()
        fixture_exercised = True
    elif args.framework == "langchain":
        from langchain_fixture import exercise
        fixture_report["adapter_fixture"] = exercise(ROOT / spec["environment"] / "bin" / "python")
        fixture_exercised = fixture_report["adapter_fixture"] is not None
    elif args.framework == "agno":
        from agno_route import binding, exercise_fixture
        with tempfile.TemporaryDirectory(prefix="agno-fixture-", dir=ROOT) as scratch:
            binding(agent=(21001, "a" * 32), retrieval=(21002, "b" * 32),
                    mcp=(21003, "c" * 32), scratch=Path(scratch), tokenizer_cache=Path(scratch),
                    listener_port=21004)
            try:
                exercise_fixture(ROOT / spec["environment"] / "bin" / "python", scratch=scratch)
            except RuntimeError as exc:
                parser.exit(1, f"{exc}\n")
        fixture_exercised = True
    elif args.framework == "livekit":
        try:
            fixture_report["adapter_fixture"] = exercise_livekit(ROOT)
        except RuntimeError as error:
            parser.error(str(error))
        fixture_exercised = fixture_report["adapter_fixture"] is not None
    print(json.dumps({"framework": args.framework, "worker": spec,
                      "mode": "plan-only", "provider_calls": 0,
                      "shared_gateway_fixture_exercised": True, "binding_shape_checked": binding_checked,
                      "adapter_fixture_exercised": fixture_exercised, **fixture_report,
                      "smoke": args.smoke, "results_dir": str(args.results_dir)}, indent=2))
    # A plan without the framework fixture is not a passing dry run.
    return 0 if fixture_exercised else 1


if __name__ == "__main__":
    raise SystemExit(main())
