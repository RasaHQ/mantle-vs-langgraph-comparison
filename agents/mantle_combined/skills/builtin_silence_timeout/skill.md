---
name: Silence Timeout
description: >
  Responds when the user has been silent for the configured timeout. Activated
  by the engine, not by routing. The read-only system item
  memory.system.silence_count says how many timeouts happened in a row, and
  agent.voice.max_silence_check_ins is the limit set in agent.yml. The skill
  checks in until the count passes that limit, then says goodbye and hangs up.
---

:::ordered_block id=main
steps:
  - id: check_count
    noop: true
    next:
      - if: "memory.system.silence_count > agent.voice.max_silence_check_ins"
        then: inform_hangup
      - else: check_in
  - id: check_in
    utter: utter_silence_timeout_check_in
    next: END
  - id: inform_hangup
    utter: utter_inform_hangup
  - id: hangup
    execute_tool: hangup
    next: END
:::
