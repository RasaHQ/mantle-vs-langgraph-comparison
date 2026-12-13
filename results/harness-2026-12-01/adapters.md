# Adapter source and benchmark integration

The seven text adapters are provided as source overlays for [the reference comparison at 60a2eac](https://github.com/RasaHQ/mantle-vs-langgraph-comparison/tree/60a2eac4df5e9e45014c1de317ed68750790c906). They use the stock scenarios, model configuration, mock tools and knowledge, and keep a distinct tracker for each conversation.

The [shared policy](../../agents/shared_policy) reuses the reference tools and flow semantics. The [grader registration](../../harness/engine_registration.py) is process-scoped and requires Rasa Pro 3.22.0.dev20261124122026 with the pinned evaluator module bytes. It reuses the original assertion and model-judge implementation. The adapter selects the existing tracker vocabulary only at assertion admission and judge entry. Actual engine labels remain in the server, tracker and output metadata. The stock comparison runner still serves the original Mantle and LangGraph profiles.

| Adapter | Original full run | Targeted replacements and supplied source | SDK requirements |
| --- | --- | --- | --- |
| [Agno](../../agents/agno/README.md) | `4873596a49f66ca650ebb6abb83f6bb2749b3371` | `eea37a3dc18e8b8ed0e4bf76343002e0e8843d5c` | [SDK pins](../../requirements/agno-sdk.txt) |
| [CrewAI](../../agents/crewai/README.md) | `a472cfd39b84e09a7a0826ce668809da23f2f688` | `87413910a821c8dd7984e6cc8c4620802a3fdda7` | [SDK pins](../../requirements/crewai-sdk.txt) |
| [Deep Agents](../../agents/deepagents/README.md) | `cae74ee7f7318c942c7edc020a7be8913aae6c41` | `a693f8e8c894eec05e7dfc87e0001d54983e8e54` | [SDK pins](../../requirements/deepagents.lock.txt) |
| [Plain LangChain](../../agents/langchain/README.md) | `0213ea67c7f0e92f762f49178270f18781ed86b8` | `ed06bd29afe877b3557ce686e7fb3050825b6b8a` | [SDK pins](../../requirements/langchain-sdk.txt) |
| [LiveKit](../../agents/livekit/README.md) | `4b6c3e166e97805b2fd5a9efbaabdb17897c1660` | `611e8c191d8f1cc64edb19bb5ca6e196fcea69d6` | [SDK pins](../../requirements/livekit.in) |
| [Pipecat](../../agents/pipecat/README.md) | `59237b38ecd6cb4f18303a24071d2dbda0a04918` | `59237b38ecd6cb4f18303a24071d2dbda0a04918` | [SDK pins](../../requirements/pipecat.lock.txt) |
| [Strands](../../agents/strands/README.md) | `01c7e59cb82d8403d1bddae9b09f44df609e964a` | `83f3a90cc1d5fa96103ec1bf80e1ee4796c6646f` | [SDK pins](../../requirements/strands.lock.txt) |

Revision IDs record the measured source. The adapter directories contain the supplied source at the right-hand revision. Pipecat ran as one corrected full cohort. Lower turn bounds in original runs motivated exact-slot replacements for several adapters. CrewAI and LiveKit also had narrowly scoped infrastructure repairs or retries. The LiveKit timing diagnostic ran separately. See the [numeric results](README.md) for the final selections.

The Deep Agents, Pipecat and Strands requirement files are full locks. The Agno, CrewAI and plain LangChain files and `livekit.in` pin the top-level packages the runs used, not their transitive dependencies. A fresh install of those four can therefore resolve newer transitive packages than the measured runs had. These files are kept exactly as measured, and [ADAPTER-SHA256SUMS](ADAPTER-SHA256SUMS) binds their bytes. The installable lock files added later for `./run.sh` (`agno.lock.txt`, `crewai.lock.txt`, `langchain.lock.txt`, `livekit.lock.txt`) are described in the [repository README](../../README.md#all-nine-frameworks); they are not part of the manifest.

Only the adapter README text changed after measurement. The adapter code and the measured requirement files are byte-identical to the measured source, and `./check.sh` verifies them against the manifest. The README entries in the manifest were re-signed once, on 11 December 2026.

Use the adapter's README for its worker entry point, SDK runtime, loopback transport, shared policy and provider-free controls. Workers take a caller-owned listener or route and per-run configuration. The evaluator and worker use their own pinned environments. Rebuilding the stock evaluator requires access to the pinned Rasa Pro wheel. The stock runner and mock MCP server stay in the reference comparison. No runtime environment is bundled with the source.
