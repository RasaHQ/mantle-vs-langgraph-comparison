---
name: Customer Satisfaction
description: "Collect customer satisfaction feedback at end of conversation."
---

:::ordered_block id=main
steps:
  - id: ask_csat
    collect: csat_score
    utterance: utter_ask_csat_score
    description: "Record satisfied or unsatisfied from the user's feedback."
  - id: thank_you
    utter: utter_thank_you_for_feedback
:::
