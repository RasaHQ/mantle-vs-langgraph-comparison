---
name: Unsupported Request Handler
description: >
  Sends a decline when the user asks for something this agent cannot help
  with. Activated by the engine's `cannot_help` tool, not by routing: the model
  decides the request is unsupported and the engine runs this skill to utter the
  decline. The seeded request type (in domain vs out of domain — both out of
  scope) selects the message. Engine-owned by skill id, so it is excluded from
  the activate enum and routing catalogue.
---

:::ordered_block id=main
steps:
  - id: gate_request_type
    noop: true
    next:
      - if: "memory.builtin_unsupported_request_handler.request_type == 'out_of_domain_out_of_scope'"
        then: decline_out_of_domain_out_of_scope
      - else: decline_in_domain_out_of_scope
  - id: decline_in_domain_out_of_scope
    utter: utter_decline_in_domain_out_of_scope
    next: END
  - id: decline_out_of_domain_out_of_scope
    utter: utter_decline_out_of_domain_out_of_scope
    next: END
:::
