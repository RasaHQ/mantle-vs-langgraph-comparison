#!/usr/bin/env bash
# Offline checks: no API key, no model call, no network needed.
#   ./check.sh             published figures, adapter source hashes, ./run.sh --dry-run
#   ./check.sh --adapters  also the adapter tests and imports (needs ./setup.sh --adapters)
# Prints one line per check and exits non-zero if any check fails.
set -uo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
export PYTHONPATH="$PWD:$PWD/agents/langgraph_native"

adapters=0
case "${1:-}" in
  "") ;;
  --adapters) adapters=1 ;;
  *) echo "usage: ./check.sh [--adapters]" >&2; exit 2 ;;
esac
[ -x .venv-rasa/bin/python ] || { echo "Run ./setup.sh first." >&2; exit 1; }

failed=0
result() { # name exit-code
  if [ "$2" = 0 ]; then echo "PASS  $1"; else echo "FAIL  $1 (exit $2)"; failed=$((failed + 1)); fi
}
sha256_check() {
  if command -v shasum >/dev/null; then shasum -a 256 -c "$@"; else sha256sum -c "$@"; fi
}

sha256_check --quiet results/harness-2026-12-01/ADAPTER-SHA256SUMS; result "adapter source matches results/harness-2026-12-01/ADAPTER-SHA256SUMS" $?
(cd results/harness-2026-12-01 && ../../.venv-rasa/bin/python -B verify.py); result "results/harness-2026-12-01/verify.py recomputes summary.json" $?
.venv-rasa/bin/python -B harness/compare.py results >/dev/null && git diff --quiet -- results/README.md
result "harness/compare.py rebuilds results/README.md unchanged" $?
./run.sh --dry-run; result "./run.sh --dry-run" $?
# harness_test FILE: a harness unit test, run by module name with harness/ importable, in .venv-rasa.
harness_test() {
  local module=${1%.py}
  PYTHONPATH="$PYTHONPATH:$PWD/harness" .venv-rasa/bin/python -B -m unittest -q "${module//\//.}"
  result "$1 (.venv-rasa)" $?
}
harness_test harness/test_run_exit.py
harness_test harness/test_turn_deadline.py

if [ "$adapters" = 1 ]; then
  # test ENV FILE: files that import pytest run under pytest; the others by module name with unittest.
  test_file() {
    local env=$1 file=$2 module
    for e in "$env"; do [ -x ".venv-$e/bin/python" ] || { echo "Run ./setup.sh --adapters first." >&2; exit 1; }; done
    if grep -q '^import pytest' "$file"; then
      ".venv-$env/bin/python" -B -m pytest -q -rs -p no:cacheprovider "$file"
    else
      module=${file%.py}; ".venv-$env/bin/python" -B -m unittest "${module//\//.}"
    fi
    result "$file (.venv-$env)" $?
  }
  test_file rasa agents/agno/test_evaluate.py
  test_file agno agents/agno/test_worker.py
  test_file crewai agents/crewai/test_empty_reply.py
  test_file rasa agents/crewai/test_evaluate.py
  test_file crewai agents/crewai/test_schema.py
  test_file crewai agents/crewai/test_service.py
  test_file deepagents agents/deepagents/test_server.py
  test_file deepagents agents/deepagents/test_session.py
  test_file rasa agents/langchain/test_evaluate.py
  test_file langchain agents/langchain/test_lane.py
  test_file langchain agents/langchain/test_turn_bound.py
  test_file rasa agents/pipecat/test_evaluate.py
  test_file pipecat agents/pipecat/test_server.py
  test_file langgraph agents/shared_policy/test_catalog.py
  for f in harness/test_adapter_process.py harness/test_adapter_lifecycle.py harness/test_adapter_live.py harness/test_provider_gateway.py; do
    harness_test "$f"
  done
  # LiveKit and Strands have no offline tests: check that their workers import in their own environments.
  .venv-livekit/bin/python -B -c 'import agents.livekit.worker, agents.livekit.server'; result "agents.livekit worker and server import (.venv-livekit)" $?
  .venv-strands/bin/python -B -c 'import agents.strands.worker'; result "agents.strands worker imports (.venv-strands)" $?
fi

if [ "$failed" = 0 ]; then echo "All checks passed. No key was used and no model was called."; else echo "$failed check(s) failed."; fi
[ "$failed" = 0 ]
