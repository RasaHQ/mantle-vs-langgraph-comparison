import json
from typing import Any, Dict, List, Text

from rasa_sdk import Action, Tracker
from rasa_sdk.events import SlotSet
from rasa_sdk.executor import CollectingDispatcher


def _extract_is_blocked(raw: Any) -> bool:
    """Pull the is_blocked flag out of a check_sim_status result.

    The MCP call stores result.content as a (possibly stringified) list of
    content blocks, e.g. '[{"type": "text", "text": {..., "is_blocked": false}}]'.
    This normalizes the shape and returns the boolean, defaulting to False.
    """
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return False
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict) and "text" in data:
        text = data["text"]
        if isinstance(text, str):
            try:
                text = json.loads(text)
            except (ValueError, TypeError):
                text = {}
        data = text
    if isinstance(data, dict):
        return bool(data.get("is_blocked", False))
    return False


class ActionExtractSimBlocked(Action):
    def name(self) -> Text:
        return "action_extract_sim_blocked"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        raw = tracker.get_slot("sim_status_data")
        return [SlotSet("sim_is_blocked", _extract_is_blocked(raw))]
