#!/usr/bin/env bash
# Creates the Python environments the benchmark needs.
#   ./setup.sh             .venv-rasa and .venv-langgraph (enough for ./run.sh)
#   ./setup.sh --adapters  also one environment per additional framework (for ./check.sh)
#
#   .venv-rasa       rasa-pro 3.22.0.dev20261124122026: Mantle agent, mock tool server, evaluation harness
#   .venv-langgraph  LangGraph agent
# They are separate because rasa-pro and the LangGraph agent pin different
# versions of litellm and websockets.
set -euo pipefail
cd "$(dirname "$0")"

adapters=0
case "${1:-}" in
  "") ;;
  --adapters) adapters=1 ;;
  *) echo "usage: ./setup.sh [--adapters]" >&2; exit 2 ;;
esac

command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }

# env NAME PYTHON REQUIREMENTS...: later files upgrade only the packages they name.
mkenv() {
  local name=$1 python=$2 req; shift 2
  uv venv --allow-existing -p "$python" ".venv-$name"
  for req in "$@"; do
    uv pip install -p ".venv-$name/bin/python" -r "$req"
  done
}

mkenv rasa 3.11 requirements/rasa.lock.txt
mkenv langgraph 3.11 requirements/langgraph.lock.txt

if [ "$adapters" = 1 ]; then
  # The offline adapter checks need pytest in .venv-rasa too (same pin as langgraph.lock.txt).
  uv pip install -p .venv-rasa/bin/python pytest==8.4.2
  # The measured Agno SDK overrides the OpenAI version required by LiteLLM.
  # Install the complete pinned set without resolving it again; the Agno
  # native fixture checks this combination before the benchmark runs.
  uv venv --allow-existing -p 3.11 .venv-agno
  uv pip install --no-deps -p .venv-agno/bin/python -r requirements/agno.lock.txt
  mkenv crewai 3.11 requirements/langgraph.lock.txt requirements/crewai-sdk.txt
  mkenv langchain 3.12 requirements/langchain.lock.txt
  mkenv deepagents 3.12 requirements/deepagents.lock.txt
  mkenv pipecat 3.11 requirements/pipecat.lock.txt
  mkenv strands 3.11 requirements/strands.lock.txt
  uv venv --allow-existing -p 3.12 .venv-livekit
  uv pip sync --require-hashes -p .venv-livekit/bin/python requirements/livekit.lock.txt
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env. Add your OPENAI_API_KEY and RASA_LICENSE to it, or export them in your shell."
fi
echo "Setup done. Next: ./run.sh --dry-run"
