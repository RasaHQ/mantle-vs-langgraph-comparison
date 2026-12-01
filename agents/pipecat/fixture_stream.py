"""Synthetic Responses stream events for the offline Pipecat fixture."""

import json


ACCOUNT = "fictional-A"
TOOL_CALL = {
    "id": "fc_fixture", "type": "function_call", "status": "completed",
    "call_id": "call_fixture_1", "name": "read_bill", "arguments": '{"account":"fictional-A"}',
}
ANSWER = "Your fictional balance is twelve dollars."
RESULT = {"balance_usd": "12.00"}
USAGE = {"input_tokens": 20, "output_tokens": 8, "total_tokens": 28,
         "input_tokens_details": {"cached_tokens": 0},
         "output_tokens_details": {"reasoning_tokens": 0}}
MESSAGE = {
    "id": "msg_fixture", "type": "message", "role": "assistant", "status": "completed",
    "content": [{"type": "output_text", "text": ANSWER, "annotations": [], "logprobs": []}],
}


def event_stream(request_index):
    first = request_index == 1
    output = TOOL_CALL if first else MESSAGE
    response = {
        "type": "response.completed",
        "response": {
            "id": f"resp_fixture_{request_index}", "object": "response", "created_at": 1.0,
            "model": "gpt-5.2", "status": "completed", "instructions": None,
            "error": None, "incomplete_details": None, "output": [output], "usage": USAGE,
            "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
        },
    }
    created = {"type": "response.created", "response": {
        **response["response"], "status": "in_progress", "output": [], "usage": None,
    }}
    added = {**output, "status": "in_progress"}
    added["arguments" if first else "content"] = "" if first else []
    start = {"type": "response.output_item.added", "output_index": 0, "item": added}
    if first:
        delta = {"type": "response.function_call_arguments.done", "output_index": 0,
                 "item_id": TOOL_CALL["id"], "arguments": TOOL_CALL["arguments"],
                 "name": TOOL_CALL["name"]}
    else:
        delta = {"type": "response.output_text.delta", "output_index": 0, "content_index": 0,
                 "item_id": MESSAGE["id"], "delta": ANSWER, "logprobs": []}
    end = {"type": "response.output_item.done", "output_index": 0, "item": output}
    return "".join(
        f"event: {event['type']}\ndata: "
        f"{json.dumps({**event, 'sequence_number': index})}\n\n"
        for index, event in enumerate((created, start, delta, end, response))
    ).encode()
