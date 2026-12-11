# Why the Mantle repeat results differed

## Judge variance

We regraded 93 Mantle conversations from the original report and 93 first-run December conversations five times each with the same stock judge, `gpt-5.1-2025-11-13`. The replay kept the original deterministic assertions fixed. December inputs use the retained judge prompts. The method used to rebuild prompts from the original report reproduced all 93 December prompts byte-for-byte. The original report’s prompt bytes are unavailable.

| Transcripts | Passes in five rounds, each of 93 | Pass-rate band | Criteria verdict varied | Final verdict varied |
| --- | --- | --- | ---: | ---: |
| Original report | 90, 90, 92, 89, 92 | 95.7%–98.9% | 5/93 | 5/93 |
| 1 Dec run 1 | 82, 83, 82, 81, 83 | 87.1%–89.2% | 3/93 | 2/93 |

The dated judge favored the conversations from the original report by 7–10 passes in every round. Across the ten criteria-verdict pairs per conversation, 24 of 930 pairs from the original report and 14 of 930 December pairs disagreed. The regrades show that judge variance alone did not close this gap on these inputs. The 930 regrades recorded $8.63339350 of separate judge usage. [Per-round evidence](judge-regrades.csv)

## Agent behavior

The deterministic transcript checks count an explicit consent question before a successful lock call, using the card named in the question when available. Wallet timing counts an agent offer before the first shipping offer. The consent denominator is successful lock calls and the wallet denominator is conversations that reached a shipping offer.

| Observation | 24 Nov original report | 25 Nov repeat | 1 Dec run 1 |
| --- | ---: | ---: | ---: |
| Asked before successful card lock | 28/33 | 27/33 | 25/32 |
| Offered wallet before shipping | 27/30 | 26/29 | 25/29 |
| Wrong-card scenario, asked before successful lock | 5/6 | 4/6 | 2/5 |
| Conversations failing deterministic assertions | 1/93 | 1/93 | 4/93 |

The first December run recorded 11 failures. Four judge verdicts cited lock consent and three cited the wallet offer. A conversation could fail more than one criterion. In the wrong-card scenario's third December attempt, the agent advanced past the first card without making the wallet offer and failed three deterministic assertions. In the wallet-first scenario's third December attempt, the agent provisioned Apple Pay and then locked the card without asking. [Eleven-scenario evidence](card-behavior.csv)

## Model snapshot and environment

All 279 retained Mantle agent rows across the original report run, 25 November and first December run record only the `gpt-5.2` alias. Exact agent snapshots behind the alias are unknown. Simulator and judge receipts identify the same dated GPT-5.1 model throughout.

The two repeat environments matched all 226 recorded Rasa and evaluator package versions and 95 LangGraph package versions, along with concurrency and timeout settings. The original report run used Python 3.11.4 and a different Mantle timeout and retry-counting implementation. The repeats used Python 3.11.18. The full installed dependency inventory for the original report and OS are unknown. On the first December run eight of the 11 Mantle failures had no logged retry. The measured differences leave any environment contribution unknown.

## Cache and cost

Mantle shares of all prompt tokens served from cache were 41.5% in the original report and 36.2%, 44.4% and 47.0% across the three December runs, with roughly 7.1 million prompt tokens per run. LangGraph's original-report and first December cache shares were 13.3% and 11.3%. Its average prompt tokens per conversation fell from about 54,849 to 49,945 between those two runs.

| Mantle main orchestration | Pooled cache share | Attempt 1 | Attempt 2 | Attempt 3 |
| --- | ---: | ---: | ---: | ---: |
| 24 Nov original report | 45.72% | 43.17% | 46.27% | 47.78% |
| 25 Nov repeat | 37.22% | 34.73% | 37.46% | 39.55% |
| 1 Dec run 1 | 39.62% | 35.04% | 40.40% | 43.11% |

Rephrase cache share was zero across those groups. Orchestration cost rose from the original report to December by $0.829115. At the recorded rates, 320,640 fewer cached tokens contributed $0.505008, 168,596 additional input tokens contributed $0.295043, and higher output contributed $0.029064. Restoring the original report’s orchestration cache share at first-run December token counts models a $0.626403 reduction in Mantle agent cost. The exact provider-visible prompt prefixes and request interleaving are unavailable in the original report’s evidence. The cause of the cache-share difference remains unknown.

## Replicate range

The three same-day Mantle sets passed 82, 85 and 85 of 93 and changed the number of passes in 14 of 31 scenarios. LangGraph passed 75, 76 and 75. The complete same-ordinal first and second set pairs returned recorded Mantle/LangGraph agent cost ratios of 1.157× and 0.952×. The third LangGraph set lacks one attempt's agent usage. The three-run recorded average ratio is 1.06×. These results measure same-day variation, with the contribution of historical drift still unknown.

LiveKit retained 23 reply-timeout failures. A separate diagnostic replay reproduced ten timeouts, each with an active provider relay at the deadline. Recorded provider relay time within those turns ranged from 28.705 to 29.955 seconds. The diagnostic outcomes were separate from the selected benchmark slots. [Recorded attempts and costs](attempts.csv)
