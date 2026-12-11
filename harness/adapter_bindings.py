"""Build explicit per-worker bindings from independently owned routes."""
from pathlib import Path
import re


def build_binding(framework, *, agent, retrieval, mcp, scratch, tokenizer_cache, max_conversations=93):
    """Each route is (port, capability); all routes must be distinct."""
    routes = (agent, retrieval, mcp)
    if any(not isinstance(route, tuple) or len(route) != 2 for route in routes):
        raise ValueError('Expected (port, capability) for each route')
    ports = [route[0] for route in routes]
    keys = [route[1] for route in routes]
    if (any(type(port) is not int or not 1024 <= port <= 65535 for port in ports)
            or len(set(ports)) != 3 or any(not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_.~-]{24,512}', key) for key in keys)
            or len(set(keys)) != 3):
        raise ValueError('Expected distinct route ports and capabilities')
    if type(max_conversations) is not int or not 1 <= max_conversations <= 93:
        raise ValueError('Expected 1 to 93 conversations')
    paths = []
    for value in (scratch, tokenizer_cache):
        path = Path(value)
        if not path.is_absolute() or path.resolve() != path or not path.is_dir():
            raise ValueError('Expected existing absolute directories')
        paths.append(str(path))
    if framework == 'pipecat':
        return {role: {'url': f'http://127.0.0.1:{port}{path}', 'capability': key}
                for role, (port, key), path in zip(
                    ('agent', 'retrieval', 'mcp'), routes, ('/v1', '/v1', '/mcp/'))}
    if framework in {'langchain', 'livekit', 'strands'}:
        binding = {'gateway_port': agent[0], 'capability': agent[1],
                'retrieval_port': retrieval[0], 'retrieval_key': retrieval[1],
                'mcp_port': mcp[0], 'mcp_token': mcp[1],
                'scratch': paths[0], 'tokenizer_cache': paths[1]}
        if framework == 'livekit':
            binding['max_conversations'] = max_conversations
        return binding
    if framework == 'agno':
        return {'agent': {'port': agent[0], 'capability': agent[1]},
                'retrieval': {'port': retrieval[0], 'capability': retrieval[1]},
                'mcp_port': mcp[0], 'mcp_token': mcp[1],
                'max_conversations': max_conversations, 'scratch': paths[0], 'tokenizer_cache': paths[1]}
    if framework == 'deepagents':
        return {role: {'port': port, 'capability': key}
                for role, (port, key) in zip(('agent', 'retrieval', 'mcp'), routes)} | {'max_conversations': max_conversations}
    if framework == 'crewai':
        return {role: {'port': port, 'capability': key}
                for role, (port, key) in zip(('agent', 'retrieval', 'mcp'), routes)} | {
                    'max_conversations': max_conversations, 'scratch': paths[0],
                    'tokenizer_cache': paths[1],
                    'policy_python': str(Path(__file__).resolve().parents[1] / '.venv-langgraph/bin/python'),
                }
    raise ValueError('This adapter binding has not been implemented')
