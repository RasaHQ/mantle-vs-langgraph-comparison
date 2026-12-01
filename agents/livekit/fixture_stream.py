"""Synthetic Responses streams shared by native text SDK probes."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from socketserver import TCPServer
import sys
from threading import Thread


class LoopbackServer(ThreadingHTTPServer):
    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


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


def event_stream(request_index, output=None):
    if output is None:
        output = TOOL_CALL if request_index == 1 else MESSAGE
    is_tool = output["type"] == "function_call"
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
    added["arguments" if is_tool else "content"] = "" if is_tool else []
    start = {"type": "response.output_item.added", "output_index": 0, "item": added}
    if is_tool:
        delta = {"type": "response.function_call_arguments.done", "output_index": 0,
                 "item_id": output["id"], "arguments": output["arguments"],
                 "name": output["name"]}
    else:
        delta = {"type": "response.output_text.delta", "output_index": 0, "content_index": 0,
                 "item_id": output["id"], "delta": output["content"][0]["text"], "logprobs": []}
    end = {"type": "response.output_item.done", "output_index": 0, "item": output}
    return "".join(
        f"event: {event['type']}\ndata: "
        f"{json.dumps({**event, 'sequence_number': index})}\n\n"
        for index, event in enumerate((created, start, delta, end, response))
    ).encode()

@contextmanager
def loopback_responses(outputs=None, *, capability=None):
    requests = []
    limit = len(outputs) if outputs is not None else 2

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            self.connection.settimeout(4)
            size = int(self.headers.get("Content-Length", "0"))
            if (self.path != "/v1/responses" or not 0 < size <= 250_000 or len(requests) >= limit
                    or (capability is not None and self.headers.get("Authorization") != f"Bearer {capability}")):
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(size))
            if request.get("stream") is not True:
                self.send_error(400)
                return
            requests.append(request)
            payload = event_stream(len(requests), None if outputs is None else outputs[len(requests) - 1])
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with LoopbackServer(("127.0.0.1", 0), Handler) as server:
        active = True

        def allow_fixture(event, args):
            if not active:
                return
            if event in {"socket.connect", "socket.sendto"} and args[1] != server.server_address:
                raise RuntimeError("Socket activity outside the qualification fixture")
            if event == "socket.getaddrinfo" and args[0] not in {"127.0.0.1", None}:
                raise RuntimeError("Name lookup outside the qualification fixture")

        sys.addaudithook(allow_fixture)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            active = False
            server.shutdown()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Fixture server did not stop")
