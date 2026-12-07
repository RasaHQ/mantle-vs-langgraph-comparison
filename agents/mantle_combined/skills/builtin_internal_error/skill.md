---
name: Internal Error
description: >
  Answers an unrecoverable error in an engine turn, such as a failed model call,
  a failed hook, or the iteration limit. Activated by the engine, not by routing.
  The read-only system item memory.system.error_reason selects the reply. The
  read-only system item memory.system.error_count says how many turns in a row
  ended in an error. Add steps before a reply to do more than speak, for example
  to hand the user to a person.
---

:::ordered_block id=main
steps:
  - id: gate_reason
    noop: true
    next:
      - if: "memory.system.error_reason == 'iteration_limit'"
        then: reply_iteration_limit
      - if: "memory.system.error_reason == 'model_call_failed'"
        then: reply_model_call_failed
      - if: "memory.system.error_reason == 'model_request_hook_failed'"
        then: reply_model_request_hook_failed
      - if: "memory.system.error_reason == 'tool_call_hook_failed'"
        then: reply_tool_call_hook_failed
      - if: "memory.system.error_reason == 'could_not_finish'"
        then: reply_could_not_finish
      - else: reply_internal_error
  - id: reply_iteration_limit
    utter: utter_iteration_limit
    next: END
  - id: reply_model_call_failed
    utter: utter_model_call_error
    next: END
  - id: reply_model_request_hook_failed
    utter: utter_model_request_hook_error
    next: END
  - id: reply_tool_call_hook_failed
    utter: utter_tool_call_hook_error
    next: END
  - id: reply_could_not_finish
    utter: utter_could_not_finish
    next: END
  - id: reply_internal_error
    utter: utter_internal_error
    next: END
:::
