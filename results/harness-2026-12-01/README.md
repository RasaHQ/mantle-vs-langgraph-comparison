# Mantle vs LangGraph repeats and seven additional agent frameworks

Mantle passed **252/279 attempts (90.3%)** across three 1 December runs. LangGraph passed **226/279 (81.0%)**. The 9.3 percentage-point gap was smaller than the original report's 15.1-point gap. Recorded agent cost averaged **$8.64 per run for Mantle and $8.17 for LangGraph**, or **1.06×**. One LangGraph attempt is missing agent usage, so the ratio uses recorded cost.

![Benchmark card with pass rates, reliable scenarios and recorded agent costs](card.webp)

[Card data](card-data.json) · [Outlined SVG](card.svg) · [Figure provenance](card-provenance.json)

## Mantle and LangGraph repeats

Each run has 31 scenarios and three attempts per scenario. A reliable resolution means all three attempts passed. Average reliable counts are arithmetic means over the individual runs.

| Framework and run | Passes | Pass rate | Reliable scenarios of 31 | Agent cost per attempt | Agent cost per reliable scenario |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mantle, original report 24 Nov | 90/93 | 96.8% | 28 | $0.092 | $0.102 |
| Mantle, 25 Nov | 86/93 | 92.5% | 26 | $0.101 | $0.120 |
| Mantle, 1 Dec run 1 | 82/93 | 88.2% | 22 | $0.101 | $0.142 |
| Mantle, 1 Dec run 2 | 85/93 | 91.4% | 24 | $0.090 | $0.117 |
| Mantle, 1 Dec run 3 | 85/93 | 91.4% | 24 | $0.087 | $0.113 |
| **Mantle, all five** | **428/465** | **92.0%** | **24.8** | **$0.094** | **$0.119** |
| LangGraph, original report 24 Nov | 76/93 | 81.7% | 22 | $0.093 | $0.132 |
| LangGraph, 25 Nov | 74/93 | 79.6% | 21 | $0.095\* | $0.141\* |
| LangGraph, 1 Dec run 1 | 75/93 | 80.6% | 22 | $0.087 | $0.123 |
| LangGraph, 1 Dec run 2 | 76/93 | 81.7% | 21 | $0.095 | $0.140 |
| LangGraph, 1 Dec run 3 | 75/93 | 80.6% | 22 | $0.082\* | $0.115\* |
| **LangGraph, all five** | **376/465** | **80.9%** | **21.6** | **$0.091\*** | **$0.130\*** |

The asterisk marks recorded lower bounds. Two 25 November LangGraph attempts and one 1 December run 3 attempt are unscored no-response outcomes with unknown agent usage. They remain in the attempted denominator. Exact role costs and averages are in [summary.json](summary.json).

## Nine-framework comparison

This table compares the first 1 December Mantle and LangGraph runs with the seven additional frameworks. All 837 slots have selected outcomes. The table contains 640 passes, 162 scored failures, and 35 reply timeouts. An attempt that exceeds the stock 30-second reply limit counts as a failure.

| Framework | Passes | Pass rate | Reliable scenarios of 31 | Scored failures | Reply timeouts | Agent cost per attempt | Agent cost per reliable scenario |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Mantle | 82/93 | 88.2% | 22 | 11 | 0 | $0.101 | $0.142 |
| Agno | 78/93 | 83.9% | 24 | 15 | 0 | $0.087 | $0.113 |
| LangGraph | 75/93 | 80.6% | 22 | 18 | 0 | $0.087 | $0.123 |
| Pipecat | 74/93 | 79.6% | 22 | 17 | 2 | $0.071\* | $0.100\* |
| Deep Agents | 72/93 | 77.4% | 20 | 19 | 2 | $0.107\* | $0.165\* |
| Plain LangChain | 68/93 | 73.1% | 21 | 25 | 0 | $0.100 | $0.148 |
| Strands | 68/93 | 73.1% | 16 | 24 | 1 | $0.086\* | $0.167\* |
| CrewAI | 66/93 | 71.0% | 17 | 20 | 7 | $0.098\* | $0.179\* |
| LiveKit | 57/93 | 61.3% | 10 | 13 | 23 | $0.070\* | $0.216\* |

Agno led on reliable scenarios with 24 of 31. Pipecat had the lowest recorded agent cost per reliable scenario. LiveKit and Pipecat had the lowest recorded per-attempt costs, both about $0.07, with incomplete usage. Costs marked with an asterisk are lower bounds. CrewAI lacks seven agent-usage records and Pipecat lacks two. The stock evaluator omits agent usage on the 2 Deep Agents, 1 Strands and 23 LiveKit timeout slots. Native receipts supply an additional $0.55696655, $0.16578415 and $2.48659316 of observed agent usage on those slots, respectively. Supplemental amounts are available separately in the CSV and summary. Provider calls without a retained usage response remain unpriced.

Cost per attempt is the stock evaluator’s captured agent spend divided by all 93 attempted slots. Cost per reliable scenario divides the same spend by three and then by the number of reliable scenarios. The simulator and judge are excluded from these ratios and recorded separately. Reliable-scenario cost in an average row is the mean of the individual run ratios.

## Method and data

- The stock agents, 31 scenario definitions, model and evaluator configuration come from [the original comparison at 60a2eac](https://github.com/RasaHQ/mantle-vs-langgraph-comparison/tree/60a2eac4df5e9e45014c1de317ed68750790c906). The four repeats use the stock Mantle and LangGraph implementations. All agents request GPT-5.2 with reasoning set to none. The evaluator's simulated customer and judge use GPT-5.1 by design, as in the original comparison; their retained completions identify GPT-5.1 dated 2025-11-13.
- Each set uses 15 concurrent conversations, a 30-second agent reply limit and a 600-second conversation limit. The stock evaluator admits four simulator and four judge calls concurrently. All adapters reuse the reference policy, mock tools and evaluator. The evaluator registration selects the existing tracker vocabulary for compatible event streams while keeping the actual engine label in result metadata. Matched provider-free parity fixtures yielded byte-identical judge requests between stock and registered paths.
- The stock LangGraph recursion limit is 80. Adapter bounds use native units such as model calls or tool steps. Pipecat uses the 30-second text-pipeline reply limit without a separate numeric step cap. Some earlier adapter runs used tighter bounds. Targeted replacements reran only the original slot after a bound or adapter repair. Timeout losses stayed in the comparison. [Adapter source, measured revisions and integration](adapters.md).
- [attempts.csv](attempts.csv) contains one numeric row per selected slot. The cohort and scenario ordinal identify the selected result. The predecessor count records how many earlier attempts in that slot were superseded. A blank cost means the stock evaluator captured no cost for that role. A separate field records additional observed native agent usage where available. [judge-regrades.csv](judge-regrades.csv) records all 930 regrades, and [card-behavior.csv](card-behavior.csv) records the deterministic transcript checks. These exports contain outcomes and usage.
- Run `python3 verify.py` from this directory to recompute the [machine-readable summary](summary.json) offline. Read [discrepancy findings](discrepancy.md) for the judge replay, behavior, environment, model provenance and cache details.
