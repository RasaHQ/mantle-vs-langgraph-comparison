"""Validate the CrewAI worker's inherited loopback and policy bindings."""

from pathlib import Path
import re


def validate_binding(binding, listener_port):
    required = {"agent", "retrieval", "mcp", "max_conversations", "scratch",
                "tokenizer_cache", "policy_python"}
    if not isinstance(binding, dict) or set(binding) != required:
        raise ValueError("Expected complete CrewAI role and policy bindings")
    ports, capabilities = [listener_port], []
    for role in ("agent", "retrieval", "mcp"):
        route = binding[role]
        if not isinstance(route, dict) or set(route) != {"port", "capability"}:
            raise ValueError("Expected a port and capability for each role")
        ports.append(route["port"])
        capability = route["capability"]
        if not isinstance(capability, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{24,512}", capability):
            raise ValueError("Invalid role capability")
        capabilities.append(capability)
    if (any(type(port) is not int or not 1024 <= port <= 65535 for port in ports)
            or len(set(ports)) != len(ports) or len(set(capabilities)) != len(capabilities)):
        raise ValueError("Worker and role routes must be distinct")
    if type(binding["max_conversations"]) is not int or not 1 <= binding["max_conversations"] <= 93:
        raise ValueError("Expected one to 93 conversations")
    for name in ("scratch", "tokenizer_cache"):
        value = binding[name]
        if not isinstance(value, str):
            raise ValueError("Expected absolute directory paths")
        path = Path(value)
        if not path.is_absolute() or path.resolve() != path or not path.is_dir():
            raise ValueError("Expected existing, unredirected absolute directories")
    value = binding["policy_python"]
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("Expected an absolute policy interpreter path")
    return {("127.0.0.1", port) for port in ports[1:]}
