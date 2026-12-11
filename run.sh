#!/usr/bin/env bash
# Run one of mantle, lg, lg-high, agno, crewai, deepagents, langchain,
# pipecat, strands or livekit. --dry-run makes no model calls; --smoke runs
# one short conversation. With no name, the three stock setups run.
set -euo pipefail
cd "$(dirname "$0")"

args=()
framework=""
setups=()
smoke=false
dry=false
value_next=false
for arg in "$@"; do
  # The value after an option that takes one is passed through unchanged,
  # even when it matches a setup or framework name (e.g. --results-dir livekit).
  if $value_next; then args+=("$arg"); value_next=false; continue; fi
  case "$arg" in
    --results-dir|--sets|--runs|--scenario|--parallelism) args+=("$arg"); value_next=true ;;
    --smoke) smoke=true ;;
    --dry-run) dry=true; args+=("$arg") ;;
    mantle|lg|lg-high) setups+=("$arg") ;;
    agno|crewai|deepagents|langchain|pipecat|strands|livekit)
      if [ -n "$framework" ]; then
        echo "Choose one adapter per command." >&2; exit 2
      fi
      framework="$arg" ;;
    *) args+=("$arg") ;;
  esac
done
if $smoke && $dry; then
  echo "Choose --dry-run or --smoke, not both." >&2; exit 2
fi
case "$framework" in
  agno|crewai|deepagents|langchain|pipecat|strands|livekit)
    if [ "${#setups[@]}" -ne 0 ]; then
      echo "Run adapters separately from stock setups." >&2; exit 2
    fi
    if $smoke; then args+=(--smoke); fi
    # Keep macOS awake during long evaluations, as for the stock setups below.
    if command -v caffeinate >/dev/null; then
      exec caffeinate -i python3 harness/run_adapter.py "$framework" ${args[@]+"${args[@]}"}
    fi
    exec python3 harness/run_adapter.py "$framework" ${args[@]+"${args[@]}"}
    ;;
esac
[ -x .venv-rasa/bin/python ] || { echo "Run ./setup.sh first." >&2; exit 1; }
if [ "${#setups[@]}" -eq 0 ]; then
  setups=(mantle lg lg-high)
fi
if $smoke; then
  args+=(--sets 1 --runs 1 --scenario order_status_happy_path --results-dir logs/smoke)
fi
# Keep macOS awake during long evaluations.
if command -v caffeinate >/dev/null; then
  exec caffeinate -i .venv-rasa/bin/python harness/run.py "${setups[@]}" ${args[@]+"${args[@]}"}
fi
exec .venv-rasa/bin/python harness/run.py "${setups[@]}" ${args[@]+"${args[@]}"}
